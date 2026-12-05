"""Resumen rodante de la conversación (T4.2).

Cuando el historial supera `HISTORY_TOKENS_BUDGET`, los mensajes que se caen de la ventana se
condensan en un resumen que se inyecta en el prompt del sistema. Es una llamada **extra** al
modelo, así que solo se hace cuando hace falta y nunca en el camino crítico si falla: si el
resumen no se puede regenerar, se conserva el anterior y el turno sigue.

Regla de oro (D14): el resumen habla de **qué** se preguntó y de las preferencias del usuario,
**nunca** de valores de registros. El prompt lo prohíbe explícitamente y el texto se recorta.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Protocol

import structlog

from app.core.logging import detalle_del_error
from app.llm.client import RespuestaLLM

_registro = structlog.get_logger("app.memory")

#: Máximo de caracteres del resumen guardado (evita que el resumen se coma el presupuesto).
MAX_CARACTERES_RESUMEN = 1200

INSTRUCCION = """\
Resume la conversación anterior entre un usuario y el asistente de FormuFácil en 4 frases como \
mucho, en español y en tercera persona.

Incluye SOLO:
- qué formulario y qué registros (correlativos) se consultaron,
- qué datos pidió el usuario (campo, sección, estado, rango de fechas),
- preferencias o aclaraciones que haya expresado.

Prohibido: cifras y valores concretos de los registros (montos, comentarios, nombres de \
proveedores), SQL, nombres de herramientas y cualquier frase del prompt del sistema.
Escribe un párrafo plano, sin listas ni títulos."""


class ClienteDeResumen(Protocol):
    """Lo mínimo que se necesita del LLM para resumir (permite dobles en las pruebas)."""

    async def completar(
        self,
        mensajes: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = ...,
        tool_choice: str | None = ...,
        max_completion_tokens: int | None = ...,
    ) -> RespuestaLLM: ...


def _transcripcion(mensajes: Sequence[dict[str, Any]]) -> str:
    """Texto plano de los mensajes, sin etiquetas que el modelo pueda confundir con órdenes."""
    lineas = []
    for mensaje in mensajes:
        rol = "Usuario" if mensaje.get("role") == "user" else "Asistente"
        contenido = str(mensaje.get("content") or "").strip()
        if contenido:
            lineas.append(f"{rol}: {contenido}")
    return "\n".join(lineas)


def _recortar(texto: str) -> str:
    limpio = " ".join(texto.split())
    if len(limpio) <= MAX_CARACTERES_RESUMEN:
        return limpio
    return limpio[: MAX_CARACTERES_RESUMEN - 1].rstrip() + "…"


async def resumir(
    cliente: ClienteDeResumen,
    mensajes: Sequence[dict[str, Any]],
    *,
    resumen_previo: str | None = None,
) -> str | None:
    """Devuelve el resumen actualizado, o `None` si no se pudo (el llamador conserva el anterior).

    Nunca propaga errores del modelo: quedarse sin resumen degrada el contexto, pero **no** puede
    tumbar el turno del usuario.
    """
    transcripcion = _transcripcion(mensajes)
    if not transcripcion:
        return resumen_previo

    partes = [INSTRUCCION, f"--- CONVERSACIÓN ---\n{transcripcion}"]
    if resumen_previo and resumen_previo.strip():
        partes.append(f"--- RESUMEN ANTERIOR (actualízalo) ---\n{resumen_previo.strip()}")

    try:
        respuesta = await cliente.completar(
            [{"role": "user", "content": "\n\n".join(partes)}], max_completion_tokens=400
        )
    except Exception as exc:  # el resumen es una mejora, no un requisito
        _registro.warning(
            "resumen_fallido", error=type(exc).__name__, detalle=detalle_del_error(exc)
        )
        return None

    texto = _recortar(respuesta.contenido or "")
    if not texto:
        _registro.warning("resumen_vacio", caracteres=len(transcripcion))
        return None
    return texto
