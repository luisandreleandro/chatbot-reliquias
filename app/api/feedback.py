"""`POST /v1/feedback`: el usuario valora una respuesta (T4.4, US-11).

Es la señal de calidad más directa que tenemos: permite saber si el bot está acertando sin
depender solo del golden set, que mide un conjunto fijo de preguntas.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from app.api.deps import DependeDeContexto, DependeDeSesionPg
from app.api.schemas import PeticionDeFeedback
from app.core.errors import NoEncontrado
from app.db import feedback_repo

router = APIRouter(prefix="/v1", tags=["feedback"])

MENSAJE_AJENO = "No encuentro ese mensaje entre tus conversaciones."


@router.post("/feedback", summary="Valora una respuesta")
async def feedback(
    peticion: PeticionDeFeedback,
    contexto: DependeDeContexto,
    sesion: DependeDeSesionPg,
) -> dict[str, Any]:
    """Guarda la valoración de un mensaje propio (404 si el mensaje no es del usuario)."""
    mensaje = await feedback_repo.mensaje_del_usuario(
        sesion, peticion.message_id, username=contexto.username
    )
    if mensaje is None or mensaje["conversacion_id"] != peticion.conversation_id:
        # No se distingue «no existe» de «no es tuyo»: no se puede sondear qué conversaciones hay.
        raise NoEncontrado(MENSAJE_AJENO)

    identificador = await feedback_repo.guardar(
        sesion,
        username=contexto.username,
        mensaje_id=peticion.message_id,
        rating=peticion.rating,
        comentario=peticion.comment,
    )

    return {"ok": True, "id": str(identificador), "rating": peticion.rating}
