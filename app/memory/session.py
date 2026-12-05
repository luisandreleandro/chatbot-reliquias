"""Preparar y cerrar un turno con el estado persistido (T4.2).

Es la pieza que une el runtime con PostgreSQL:

- **Antes del turno** (`preparar`): busca o crea la conversación del usuario, aplica la ventana de
  historial y el presupuesto de tokens, regenera el resumen rodante si toca y devuelve el estado
  de trabajo guardado (lo que resuelve «¿y en MEDIO AMBIENTE?»).
- **Después del turno** (`registrar_pregunta` / `registrar_respuesta`): guarda los mensajes, el
  consumo de tokens y el estado de trabajo.

El `username` siempre sale del JWT y **toda** consulta filtra por él: si el `conversacion_id` que
manda el cliente es de otro usuario, se trata como inexistente y se abre una conversación nueva.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db import conversacion_repo as repo
from app.memory import summarizer
from app.memory.short_term import decidir, texto_de_resumen
from app.memory.summarizer import ClienteDeResumen

_registro = structlog.get_logger("app.memory")


@dataclass(frozen=True, slots=True)
class ContextoDeConversacion:
    """Lo que necesita el runtime antes de responder."""

    conversacion_id: uuid.UUID
    historial: list[dict[str, Any]] = field(default_factory=list)
    #: Texto del resumen rodante para el prompt del sistema (vacío si no hay).
    bloque_de_resumen: str = ""
    #: Estado de trabajo guardado (`cod_form`, correlativo, filtros vigentes…).
    estado: dict[str, Any] = field(default_factory=dict)
    #: ¿Se regeneró el resumen en esta llamada?
    resumido: bool = False
    #: Tokens del historial que se va a enviar (medidos o estimados).
    tokens_historial: int = 0


async def preparar(
    sesion: AsyncSession,
    settings: Settings,
    *,
    username: str,
    cod_form: int | None = None,
    conversacion_id: uuid.UUID | None = None,
    resumidor: ClienteDeResumen | None = None,
) -> ContextoDeConversacion:
    """Contexto del turno: conversación, ventana de historial, resumen y estado de trabajo."""
    conversacion = None
    if conversacion_id is not None:
        conversacion = await repo.obtener_conversacion(sesion, conversacion_id, username=username)
    if conversacion is None:
        # Sin identificador, o uno que no es del usuario: se intenta retomar la última sesión
        # abierta del propio usuario y, si no hay, se abre una nueva.
        conversacion = await repo.conversacion_activa(
            sesion, username, cod_form=cod_form, minutos=int(settings.session_idle_minutes)
        )
    if conversacion is None:
        nuevo = await repo.crear_conversacion(
            sesion, username, cod_form_defecto=cod_form, estado={"cod_form": cod_form}
        )
        return ContextoDeConversacion(conversacion_id=nuevo, estado={"cod_form": cod_form})

    mensajes = await repo.mensajes_para_resumen(sesion, conversacion.id)
    decision = decidir(
        [m for m in mensajes if m["role"] in repo.ROLES_DE_HISTORIAL],
        turnos=int(settings.history_turns),
        presupuesto=int(settings.history_tokens_budget),
    )

    resumen = conversacion.resumen
    resumido = False
    if decision.resumir and resumidor is not None:
        # Solo se resume lo que se cae de la ventana; si el resumen falla, se conserva el anterior.
        fuera = mensajes[: decision.a_resumir]
        nuevo_resumen = await summarizer.resumir(resumidor, fuera, resumen_previo=resumen)
        if nuevo_resumen is not None:
            await repo.guardar_resumen(sesion, conversacion.id, nuevo_resumen)
            await repo.resumir_hasta(sesion, conversacion.id, hasta=decision.a_resumir)
            resumen = nuevo_resumen
            resumido = True
            _registro.info(
                "resumen_rodante",
                conversacion_id=str(conversacion.id),
                mensajes_resumidos=decision.a_resumir,
            )

    return ContextoDeConversacion(
        conversacion_id=conversacion.id,
        historial=decision.historial,
        bloque_de_resumen=texto_de_resumen(resumen),
        estado=dict(conversacion.estado or {}),
        resumido=resumido,
        tokens_historial=decision.tokens_ventana,
    )


async def registrar_pregunta(
    sesion: AsyncSession,
    conversacion_id: uuid.UUID,
    texto: str,
) -> None:
    """Guarda el mensaje del usuario **antes** de llamar al modelo.

    Así, si el turno falla, la conversación conserva lo que el usuario preguntó y puede reintentar
    sin repetirlo.
    """
    await repo.agregar_mensaje(sesion, conversacion_id, "user", texto)


async def registrar_respuesta(
    sesion: AsyncSession,
    conversacion_id: uuid.UUID,
    *,
    texto: str,
    tokens_prompt: int | None = None,
    tokens_completion: int | None = None,
    estado: dict[str, Any] | None = None,
) -> uuid.UUID:
    """Guarda la respuesta del bot, su consumo y el estado de trabajo resultante.

    Devuelve el id del mensaje guardado: es lo que hay que mandar en `POST /v1/feedback` para
    valorar **esta** respuesta concreta (antes no se devolvía y el feedback era inalcanzable).
    """
    mensaje_id = await repo.agregar_mensaje(
        sesion,
        conversacion_id,
        "assistant",
        texto,
        tokens_prompt=tokens_prompt,
        tokens_completion=tokens_completion,
    )
    if estado:
        await repo.guardar_estado(sesion, conversacion_id, estado)
    return mensaje_id
