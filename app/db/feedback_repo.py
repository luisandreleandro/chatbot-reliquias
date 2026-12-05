"""Feedback del usuario sobre una respuesta (T4.4, US-11).

`POST /v1/feedback` guarda una valoración (`rating` = 1 me sirvió, -1 no, 0 neutro) sobre un
mensaje concreto. Es lo que permite medir la calidad percibida sin inventar métricas: el usuario
dice si la respuesta le valió.

Como todo lo demás, filtra por `username`: un `message_id` que no sea de una conversación del
usuario se comporta igual que uno inexistente (404), así que nadie puede valorar conversaciones
ajenas ni descubrir cuáles existen.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Conversacion, Feedback, Mensaje


async def mensaje_del_usuario(
    sesion: AsyncSession, mensaje_id: uuid.UUID, *, username: str
) -> dict[str, Any] | None:
    """Mensaje del usuario (con su conversación) o `None` si no es suyo."""
    fila = (
        await sesion.execute(
            select(Mensaje, Conversacion.username)
            .join(Conversacion, Conversacion.id == Mensaje.conversacion_id)
            .where(Mensaje.id == mensaje_id)
        )
    ).first()
    if fila is None:
        return None
    mensaje, dueño = fila
    if dueño != username:
        return None
    return {
        "id": mensaje.id,
        "conversacion_id": mensaje.conversacion_id,
        "rol": mensaje.rol,
        "contenido": mensaje.contenido,
    }


async def guardar(
    sesion: AsyncSession,
    *,
    username: str,
    mensaje_id: uuid.UUID,
    rating: int,
    comentario: str | None = None,
) -> uuid.UUID:
    """Guarda una valoración y devuelve su identificador."""
    fila = Feedback(
        username=username,
        mensaje_id=mensaje_id,
        rating=rating,
        comentario=comentario,
    )
    sesion.add(fila)
    await sesion.flush()
    return fila.id


async def listar(sesion: AsyncSession, username: str, *, limite: int = 100) -> list[dict[str, Any]]:
    """Valoraciones del usuario, de la más reciente a la más antigua."""
    filas = (
        await sesion.execute(
            select(Feedback)
            .where(Feedback.username == username)
            .order_by(Feedback.creado_en.desc())
            .limit(max(1, limite))
        )
    ).scalars()
    return [
        {
            "id": fila.id,
            "mensaje_id": fila.mensaje_id,
            "rating": fila.rating,
            "comentario": fila.comentario,
            "creado_en": fila.creado_en,
        }
        for fila in filas
    ]


#: Longitud máxima del comentario que se trae el informe (es para leerlo, no para archivarlo).
LARGO_DEL_COMENTARIO = 200


async def resumen_de_feedback(
    sesion: AsyncSession,
    *,
    desde: datetime,
    hasta: datetime | None = None,
    comentarios: int = 10,
) -> dict[str, Any]:
    """Valoraciones del periodo: cuántas, de qué tipo y qué dijeron los usuarios (T8.2).

    Es lo que hace **medible** el piloto. Hasta ahora el endpoint guardaba valoraciones que nadie
    leía: sin este agregado, el feedback existía y no servía para decidir nada.

    Devuelve conteos y los últimos comentarios con texto. La satisfacción (útil/no útil) la calcula
    quien presenta el informe, no aquí: así el repositorio no decide qué es «ir bien».
    """
    consulta = select(
        func.count().label("total"),
        func.count(func.distinct(Feedback.username)).label("usuarios"),
        func.coalesce(func.sum(case((Feedback.rating > 0, 1), else_=0)), 0).label("utiles"),
        func.coalesce(func.sum(case((Feedback.rating < 0, 1), else_=0)), 0).label("no_utiles"),
        func.coalesce(func.sum(case((Feedback.rating == 0, 1), else_=0)), 0).label("neutrales"),
    ).where(Feedback.creado_en >= desde)
    if hasta is not None:
        consulta = consulta.where(Feedback.creado_en < hasta)
    fila = (await sesion.execute(consulta)).one()

    con_texto = select(Feedback.username, Feedback.rating, Feedback.comentario).where(
        Feedback.creado_en >= desde,
        Feedback.comentario.is_not(None),
        Feedback.comentario != "",
    )
    if hasta is not None:
        con_texto = con_texto.where(Feedback.creado_en < hasta)
    recientes = (
        await sesion.execute(
            con_texto.order_by(Feedback.creado_en.desc()).limit(max(1, int(comentarios)))
        )
    ).all()

    return {
        "total": int(fila.total or 0),
        "usuarios": int(fila.usuarios or 0),
        "utiles": int(fila.utiles or 0),
        "no_utiles": int(fila.no_utiles or 0),
        "neutrales": int(fila.neutrales or 0),
        "comentarios": [
            {
                "username": renglon.username,
                "rating": int(renglon.rating),
                "comentario": str(renglon.comentario or "")[:LARGO_DEL_COMENTARIO],
            }
            for renglon in recientes
        ],
    }
