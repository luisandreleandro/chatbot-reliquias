"""Armado del contexto de un turno (T3.4, `docs/02_DISENO.md §1.1`).

El contexto que recibe el modelo se compone de: prompt del sistema (rol + formulario activo +
reglas de negocio) → bloque de estado de trabajo → ventana de historial → mensaje del usuario.

Aquí solo se arma la **lista de mensajes**; la memoria de largo plazo y el resumen llegarán en la
Fase 4 y se inyectan como texto en el prompt del sistema (nunca como mensajes de sistema nuevos,
para que el modelo no confunda datos con instrucciones).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from app.catalog.normalize import extract_correlativo
from app.catalog.service import FormularioInfo
from app.tools.base import EstadoDeTurno

MENSAJES_POR_TURNO = 2


def construir_mensajes(
    *,
    sistema: str,
    mensaje: str,
    historial: Sequence[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Lista de mensajes del turno: sistema, historial y el mensaje del usuario."""
    mensajes: list[dict[str, Any]] = [{"role": "system", "content": sistema}]
    if historial:
        mensajes.extend(dict(previo) for previo in historial)
    mensajes.append({"role": "user", "content": mensaje})
    return mensajes


def recortar_historial(historial: Sequence[dict[str, Any]], *, turnos: int) -> list[dict[str, Any]]:
    """Conserva los últimos `turnos` intercambios completos del historial.

    El recorte es por **turnos**, no por mensajes: cortar en medio de un par
    usuario/asistente deja al modelo con respuestas huérfanas.
    """
    if turnos <= 0 or not historial:
        return []
    return [dict(previo) for previo in list(historial)[-turnos * MENSAJES_POR_TURNO :]]


def bloque_de_estado(formulario: FormularioInfo, estado: EstadoDeTurno) -> str:
    """Texto con el estado de trabajo del turno (lo que resuelve «¿y en MEDIO AMBIENTE?»).

    Se inyecta en el prompt del sistema. Si no hay nada que recordar (es el primer turno),
    devuelve una cadena vacía y no ensucia el prompt.
    """
    if estado.correlativo is None and not estado.resultados:
        return ""

    lineas = [f"Estado de la conversación: formulario {formulario.cod_form} ({formulario.nombre})."]
    if estado.correlativo:
        lineas.append(
            f"Último registro consultado: {estado.correlativo}. Si el usuario no indica otro, "
            "se refiere a ese."
        )
    if estado.resultados:
        referencias = ", ".join(sorted(estado.resultados))
        lineas.append(
            f"Resultados disponibles por referencia para otras herramientas: {referencias}."
        )
    return "\n".join(lineas)


def ultimo_correlativo(mensajes: Sequence[dict[str, Any]]) -> str | None:
    """Busca el último correlativo mencionado en la conversación (pista de contexto).

    Sirve para que el agente entienda «¿y en MEDIO AMBIENTE?» aunque no repita el correlativo:
    el estado de trabajo se siembra con lo último que apareció en la conversación.
    """
    for mensaje in reversed(mensajes):
        correlativo = extract_correlativo(str(mensaje.get("content") or ""))
        if correlativo:
            return correlativo
    return None
