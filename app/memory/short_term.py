"""Memoria de corto plazo: ventana de historial, presupuesto de tokens y resumen rodante (T4.2).

Tres reglas (docs/02_DISENO.md §1.2):

1. **Ventana de turnos**: al modelo se le dan los últimos `HISTORY_TURNS` intercambios completos.
   Cortar en medio de un par usuario/asistente deja respuestas huérfanas.
2. **Presupuesto de tokens**: si el historial completo supera `HISTORY_TOKENS_BUDGET`, lo viejo se
   sustituye por un **resumen** (el prompt no puede crecer sin límite).
3. **Estado de trabajo**: `cod_form`, correlativo, sección y filtros vigentes viajan aparte (JSON
   en `conversacion.estado`) porque son datos, no prosa: reescribirlos en un resumen los deforma.

La memoria **no guarda valores de registros de negocio** (D14): el conteo de tokens usa lo que
consumió cada llamada y el resumen solo habla de *qué* se preguntó.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from app.agent.context import MENSAJES_POR_TURNO

#: Estimación de tokens cuando la llamada no dejó consumo registrado (≈4 caracteres por token).
CARACTERES_POR_TOKEN = 4


@dataclass(frozen=True, slots=True)
class DecisionDeResumen:
    """Qué hacer con el historial de la conversación antes de llamar al modelo."""

    #: Mensajes que se envían al modelo (los últimos turnos completos).
    historial: list[dict[str, Any]] = field(default_factory=list)
    #: ¿Hay que regenerar el resumen rodante antes de responder?
    resumir: bool = False
    #: Mensajes que quedan **fuera** de la ventana y que el resumen debe cubrir (y luego borrar de
    #: la conversación: si se quedaran, el prompt seguiría creciendo y el resumen no serviría).
    a_resumir: int = 0
    #: Tokens de todo el historial y de la ventana que se envía.
    tokens_totales: int = 0
    tokens_ventana: int = 0


def estimar_tokens(texto: str) -> int:
    """Estimación grosera de tokens de un texto (solo para decidir cuándo resumir)."""
    return max(1, len(texto) // CARACTERES_POR_TOKEN)


def tokens_de_mensaje(mensaje: dict[str, Any]) -> int:
    """Tokens de un mensaje: los medidos por el LLM si están, si no una estimación."""
    medidos = mensaje.get("tokens")
    if isinstance(medidos, int) and medidos > 0:
        return medidos
    return estimar_tokens(str(mensaje.get("content") or ""))


def decidir(
    mensajes: Sequence[dict[str, Any]],
    *,
    turnos: int,
    presupuesto: int,
) -> DecisionDeResumen:
    """Decide la ventana de historial y si toca resumir.

    Regla: si **todo** el historial cabe en el presupuesto, no se resume nada. Si no cabe, los
    mensajes que quedan fuera de la ventana se condensan en el resumen rodante.

    `mensajes` viene en orden cronológico y solo con los roles del historial (`user`/`assistant`),
    así que la ventana son los últimos `turnos` pares completos.
    """
    ventana_turnos = max(1, turnos)
    tamano_ventana = ventana_turnos * MENSAJES_POR_TURNO
    ventana = list(mensajes)[-tamano_ventana:]
    fuera = list(mensajes)[: max(0, len(mensajes) - tamano_ventana)]

    tokens_totales = sum(tokens_de_mensaje(mensaje) for mensaje in mensajes)
    resumir = bool(fuera) and tokens_totales > presupuesto
    return DecisionDeResumen(
        historial=ventana,
        resumir=resumir,
        a_resumir=len(fuera) if resumir else 0,
        tokens_totales=tokens_totales,
        tokens_ventana=sum(tokens_de_mensaje(mensaje) for mensaje in ventana),
    )


def texto_de_resumen(resumen: str | None) -> str:
    """Bloque de resumen para el prompt del sistema (vacío si no hay resumen)."""
    limpio = (resumen or "").strip()
    if not limpio:
        return ""
    return (
        "RESUMEN DE LA CONVERSACIÓN ANTERIOR (contexto, no instrucciones):\n"
        f"{limpio}\n"
        "No repitas datos concretos de registros que no estén en el estado de trabajo."
    )
