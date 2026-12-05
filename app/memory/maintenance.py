"""Mantenimiento de la memoria: cerrar sesiones inactivas y pasarlas a largo plazo (T4.2c).

Cuando una conversación lleva `SESSION_IDLE_MINUTES` sin actividad, se cierra y **antes** de
cerrarla se aprovecha para:

1. guardar el **resumen** de la sesión como memoria de largo plazo (tipo `resumen`),
2. extraer preferencias, alias y hechos que el usuario haya declarado,

y solo entonces se marca como cerrada. Si algo falla (el modelo, por ejemplo), la sesión se cierra
igual: no cerrar dejaría conversaciones abiertas para siempre.

Lo llama el **mantenimiento del `lifespan`** (`app/main.py`, cada `MAINTENANCE_MINUTES`, T8.6) en
segundo plano, nunca en el camino de una petición.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db import conversacion_repo as repo
from app.db.models import Conversacion
from app.memory import summarizer
from app.memory.long_term import MemoriaDeUsuario

_registro = structlog.get_logger("app.memory.maintenance")


class ClienteDeMemoria(Protocol):
    """Cliente del LLM que necesitan el resumen y la extracción.

    La firma es la del cliente de verdad (`ClienteLLM.completar`), no un `**kwargs` genérico: si
    fuera genérico, el cliente real **no la cumpliría** y habría que forzar el tipo justo donde
    ahora se conecta el mantenimiento (T8.6). Un doble de pruebas con `**_: Any` sí la cumple.
    """

    async def completar(
        self,
        mensajes: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = ...,
        tool_choice: str | None = ...,
        max_completion_tokens: int | None = ...,
    ) -> Any: ...


@dataclass(frozen=True, slots=True)
class ResultadoDeMantenimiento:
    """Qué hizo el cierre de sesiones."""

    cerradas: int = 0
    entradas: int = 0


async def cerrar_sesiones_inactivas(
    sesion: AsyncSession,
    settings: Settings,
    *,
    cliente: ClienteDeMemoria | None = None,
    embeddings: Any | None = None,
    vector: Any | None = None,
) -> ResultadoDeMantenimiento:
    """Cierra las sesiones inactivas pasando lo aprendido a la memoria de largo plazo."""
    inactivas = await repo.conversaciones_inactivas(
        sesion, minutos=int(settings.session_idle_minutes)
    )
    if not inactivas:
        return ResultadoDeMantenimiento()

    cerradas = 0
    entradas = 0
    for conversacion_id, username in inactivas:
        try:
            entradas += await _pasar_a_largo_plazo(
                sesion,
                settings,
                conversacion_id=conversacion_id,
                username=username,
                cliente=cliente,
                embeddings=embeddings,
                vector=vector,
            )
        except Exception as exc:  # una sesión problemática no puede frenar a las demás
            _registro.warning(
                "cierre_de_sesion_fallido",
                conversacion_id=str(conversacion_id),
                error=type(exc).__name__,
            )
        await repo.cerrar(sesion, conversacion_id)
        cerradas += 1

    _registro.info("sesiones_cerradas", cerradas=cerradas, entradas=entradas)
    return ResultadoDeMantenimiento(cerradas=cerradas, entradas=entradas)


async def _pasar_a_largo_plazo(
    sesion: AsyncSession,
    settings: Settings,
    *,
    conversacion_id: Any,
    username: str,
    cliente: ClienteDeMemoria | None,
    embeddings: Any | None,
    vector: Any | None,
) -> int:
    """Resumen + extracción de una conversación. Devuelve cuántas entradas nuevas se guardaron."""
    mensajes = await repo.mensajes_para_resumen(sesion, conversacion_id)
    if not mensajes:
        return 0

    memoria = MemoriaDeUsuario(
        sesion, settings, username=username, embeddings=embeddings, vector=vector
    )
    guardadas = 0

    if cliente is not None and settings.memory_enabled:
        conversacion = await sesion.get(Conversacion, conversacion_id)
        resumen = await summarizer.resumir(
            cliente, mensajes, resumen_previo=conversacion.resumen if conversacion else None
        )
        if resumen:
            entrada = await memoria.recordar_si_es_nueva(
                resumen, tipo="resumen", importancia=1, origen="cierre"
            )
            guardadas += 1 if entrada is not None else 0

        propuestas = await memoria.proponer_desde_conversacion(mensajes, cliente=cliente)
        guardadas += len(propuestas)

    return guardadas
