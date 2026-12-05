"""Repositorio de conversaciones y mensajes en PostgreSQL (T4.2).

Todo método que devuelve datos de un usuario **filtra por `username`** (RF-24): el
`conversation_id` viene del cliente, así que nunca se confía en él por sí solo. Si la conversación
es de otro usuario, se comporta como si no existiera.

Aquí no hay lógica de negocio: solo lectura/escritura del estado. Las reglas de ventana de
historial y resumen viven en `app/memory/short_term.py`.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import CursorResult, delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Conversacion, Mensaje

#: Roles que forman el historial que se le devuelve al modelo (las observaciones de tools no se
#: reinyectan: el modelo ya las vio dentro de su turno y volver a dárselas infla el prompt).
ROLES_DE_HISTORIAL = ("user", "assistant")


async def crear_conversacion(
    sesion: AsyncSession,
    username: str,
    *,
    cod_form_defecto: int | None = None,
    conversacion_id: uuid.UUID | None = None,
    estado: dict[str, Any] | None = None,
) -> uuid.UUID:
    """Crea una sesión de chat y devuelve su identificador."""
    conversacion = Conversacion(
        id=conversacion_id or uuid.uuid4(),
        username=username,
        cod_form_defecto=cod_form_defecto,
        estado=estado or {},
    )
    sesion.add(conversacion)
    await sesion.flush()
    return conversacion.id


async def obtener_conversacion(
    sesion: AsyncSession, conversacion_id: uuid.UUID, *, username: str
) -> Conversacion | None:
    """Conversación del usuario (o `None` si no es suya: no se distingue de «no existe»)."""
    resultado = await sesion.execute(
        select(Conversacion).where(
            Conversacion.id == conversacion_id, Conversacion.username == username
        )
    )
    return resultado.scalar_one_or_none()


async def conversacion_activa(
    sesion: AsyncSession,
    username: str,
    *,
    cod_form: int | None = None,
    minutos: int,
) -> Conversacion | None:
    """Última conversación del usuario no cerrada y sin superar la inactividad.

    Es lo que permite que el usuario escriba «¿y en MEDIO AMBIENTE?» sin repetir el contexto
    aunque el cliente no mande `conversation_id` (US-5).
    """
    limite = datetime.now(UTC) - timedelta(minutes=max(1, minutos))
    consulta = (
        select(Conversacion)
        .where(
            Conversacion.username == username,
            Conversacion.cerrada.is_(False),
            Conversacion.actualizada_en >= limite,
        )
        .order_by(Conversacion.actualizada_en.desc())
        .limit(1)
    )
    if cod_form is not None:
        consulta = consulta.where(Conversacion.cod_form_defecto == cod_form)
    resultado = await sesion.execute(consulta)
    return resultado.scalar_one_or_none()


async def agregar_mensaje(
    sesion: AsyncSession,
    conversacion_id: uuid.UUID,
    rol: str,
    contenido: str,
    *,
    tokens_prompt: int | None = None,
    tokens_completion: int | None = None,
) -> uuid.UUID:
    """Guarda un mensaje y marca la conversación como actualizada. Devuelve su id.

    El `flush()` es obligatorio: la fábrica de sesiones usa `autoflush=False` (para que ningún
    `SELECT` dispare escrituras por sorpresa), así que sin él el mensaje se queda pendiente y
    cualquier consulta posterior de la misma sesión —el historial del turno— no lo vería.

    Se devuelve el identificador porque es lo que el cliente necesita para **valorar** una
    respuesta (`POST /v1/feedback` exige el `message_id`): sin devolverlo aquí, el feedback era
    inalcanzable desde el front.
    """
    mensaje = Mensaje(
        conversacion_id=conversacion_id,
        rol=rol,
        contenido=contenido,
        tokens_prompt=tokens_prompt,
        tokens_completion=tokens_completion,
    )
    sesion.add(mensaje)
    await sesion.flush()
    await sesion.execute(
        update(Conversacion)
        .where(Conversacion.id == conversacion_id)
        .values(actualizada_en=func.now())
    )
    return mensaje.id


async def historial(
    sesion: AsyncSession,
    conversacion_id: uuid.UUID,
    *,
    limite: int | None = None,
) -> list[dict[str, Any]]:
    """Mensajes de la conversación en orden cronológico, listos para el modelo.

    Con `limite` se devuelven los **últimos** N (pero en orden cronológico: el modelo necesita
    leerlos en el orden en que ocurrieron).
    """
    consulta = (
        select(Mensaje.rol, Mensaje.contenido)
        .where(Mensaje.conversacion_id == conversacion_id, Mensaje.rol.in_(ROLES_DE_HISTORIAL))
        .order_by(Mensaje.secuencia.desc())
    )
    if limite is not None and limite > 0:
        consulta = consulta.limit(limite)
    filas = (await sesion.execute(consulta)).all()
    return [{"role": fila.rol, "content": fila.contenido} for fila in reversed(filas)]


async def mensajes_para_resumen(
    sesion: AsyncSession, conversacion_id: uuid.UUID, *, limite: int = 200
) -> list[dict[str, Any]]:
    """Mensajes con su consumo de tokens, para decidir si toca resumir."""
    filas = (
        await sesion.execute(
            select(
                Mensaje.rol,
                Mensaje.contenido,
                Mensaje.tokens_prompt,
                Mensaje.tokens_completion,
                Mensaje.creado_en,
            )
            .where(Mensaje.conversacion_id == conversacion_id)
            .order_by(Mensaje.secuencia.asc())
            .limit(limite)
        )
    ).all()
    return [
        {
            "role": fila.rol,
            "content": fila.contenido,
            "tokens": (fila.tokens_prompt or 0) + (fila.tokens_completion or 0),
            "creado_en": fila.creado_en,
        }
        for fila in filas
    ]


async def guardar_estado(
    sesion: AsyncSession, conversacion_id: uuid.UUID, estado: dict[str, Any]
) -> None:
    """Guarda el estado de trabajo (lo que resuelve las elipsis entre turnos)."""
    await sesion.execute(
        update(Conversacion)
        .where(Conversacion.id == conversacion_id)
        .values(estado=estado, actualizada_en=func.now())
    )


async def guardar_resumen(
    sesion: AsyncSession, conversacion_id: uuid.UUID, resumen: str | None
) -> None:
    """Guarda el resumen rodante de la conversación."""
    await sesion.execute(
        update(Conversacion).where(Conversacion.id == conversacion_id).values(resumen=resumen)
    )


async def resumir_hasta(sesion: AsyncSession, conversacion_id: uuid.UUID, *, hasta: int) -> int:
    """Borra los mensajes más antiguos ya resumidos y devuelve cuántos se borraron.

    El resumen sustituye a los mensajes viejos: si se quedaran, el prompt seguiría creciendo y el
    resumen no serviría de nada.
    """
    if hasta <= 0:
        return 0
    antiguos = (
        select(Mensaje.id)
        .where(Mensaje.conversacion_id == conversacion_id)
        .order_by(Mensaje.secuencia.asc())
        .limit(hasta)
    )
    resultado = await sesion.execute(delete(Mensaje).where(Mensaje.id.in_(antiguos)))
    return int(resultado.rowcount) if isinstance(resultado, CursorResult) else 0


async def conversaciones_inactivas(
    sesion: AsyncSession, *, minutos: int
) -> list[tuple[uuid.UUID, str]]:
    """Sesiones sin actividad y sin cerrar, con su dueño (para extraer memoria antes de cerrar)."""
    limite = datetime.now(UTC) - timedelta(minutes=max(1, minutos))
    filas = (
        await sesion.execute(
            select(Conversacion.id, Conversacion.username)
            .where(Conversacion.cerrada.is_(False), Conversacion.actualizada_en < limite)
            .order_by(Conversacion.actualizada_en.asc())
        )
    ).all()
    return [(fila.id, fila.username) for fila in filas]


async def cerrar(sesion: AsyncSession, conversacion_id: uuid.UUID) -> None:
    """Marca una conversación como cerrada."""
    await sesion.execute(
        update(Conversacion).where(Conversacion.id == conversacion_id).values(cerrada=True)
    )


async def cerrar_conversaciones_inactivas(sesion: AsyncSession, *, minutos: int) -> list[uuid.UUID]:
    """Cierra las sesiones sin actividad y devuelve sus identificadores.

    Lo usa la tarea de inactividad (T4.2c) para disparar el resumen a largo plazo.
    """
    identificadores = [
        conversacion_id
        for conversacion_id, _ in await conversaciones_inactivas(sesion, minutos=minutos)
    ]
    if identificadores:
        await sesion.execute(
            update(Conversacion).where(Conversacion.id.in_(identificadores)).values(cerrada=True)
        )
    return identificadores


async def resumen_de_mensajes(
    sesion: AsyncSession, *, desde: datetime, hasta: datetime | None = None
) -> dict[str, int]:
    """Mensajes y **tokens** del periodo, por rol (T7.2).

    Es la parte económica del informe: los tokens de prompt son lo que se le manda al modelo en
    cada llamada (prompt del sistema + historial + observaciones de tools) y los de completion lo
    que escribe. Sin esto, «el bot va bien» no dice nada sobre lo que cuesta.
    """
    consulta = (
        select(
            Mensaje.rol,
            func.count().label("mensajes"),
            func.coalesce(func.sum(Mensaje.tokens_prompt), 0).label("tokens_prompt"),
            func.coalesce(func.sum(Mensaje.tokens_completion), 0).label("tokens_completion"),
        )
        .where(Mensaje.creado_en >= desde)
        .group_by(Mensaje.rol)
    )
    if hasta is not None:
        consulta = consulta.where(Mensaje.creado_en < hasta)
    filas = (await sesion.execute(consulta)).all()

    resumen = {
        "mensajes": 0,
        "preguntas": 0,
        "respuestas": 0,
        "tokens_prompt": 0,
        "tokens_completion": 0,
    }
    for fila in filas:
        mensajes = int(fila.mensajes or 0)
        resumen["mensajes"] += mensajes
        resumen["preguntas" if fila.rol == "user" else "respuestas"] += mensajes
        resumen["tokens_prompt"] += int(fila.tokens_prompt or 0)
        resumen["tokens_completion"] += int(fila.tokens_completion or 0)
    return resumen


async def ultimas_respuestas(
    sesion: AsyncSession, *, desde: datetime, limite: int = 200
) -> list[str]:
    """Últimas respuestas del asistente del periodo (para analizar «no sé» y fugas, T7.2).

    Se traen **solo** las respuestas, recortadas a 1000 caracteres y con un tope de filas: el
    informe mira patrones de lenguaje, no conversaciones enteras. No filtra por usuario porque es
    un informe operativo, no una consulta de usuario.
    """
    consulta = (
        select(Mensaje.contenido)
        .where(Mensaje.rol == "assistant", Mensaje.creado_en >= desde)
        .order_by(Mensaje.secuencia.desc())
        .limit(max(1, limite))
    )
    return [str(contenido)[:1000] for contenido in (await sesion.execute(consulta)).scalars()]
