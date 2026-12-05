"""Auditoría de tool-calls en PostgreSQL (T4.3, RF-7).

Guarda **qué tool se ejecutó, con qué parámetros, cuánto tardó y si falló**, con el `request_id`
del turno y la conversación a la que pertenece. Nunca guarda la respuesta ni los datos de los
registros: los parámetros son lo que el modelo pidió (y `registry.py` ya los recorta a 200
caracteres), lo justo para reproducir un incidente.

Todo filtra por `username`: la auditoría de un usuario no se consulta ni se borra desde otro
(RF-24). Es la base del panel de explotación y de la retención configurable de `04_SEGURIDAD §8`.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import structlog
from sqlalchemy import CursorResult, case, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AuditoriaTool

if TYPE_CHECKING:  # sin arrastrar el registro de tools a la capa de datos
    from app.tools.registry import EntradaDeAuditoria

_registro = structlog.get_logger("app.db.auditoria")


def _a_dict(fila: AuditoriaTool) -> dict[str, Any]:
    """Entrada de auditoría lista para consumir (sin exponer el ORM)."""
    return {
        "id": fila.id,
        "request_id": fila.request_id,
        "conversacion_id": fila.conversacion_id,
        "username": fila.username,
        "tool": fila.tool,
        "parametros": fila.parametros,
        "filas": fila.filas,
        "ms": fila.ms,
        "ok": fila.ok,
        "error": fila.error,
        "creado_en": fila.creado_en,
    }


async def registrar(
    sesion: AsyncSession,
    entradas: list[EntradaDeAuditoria],
    *,
    conversacion_id: uuid.UUID | None = None,
) -> int:
    """Persiste las ejecuciones de un turno y devuelve cuántas filas escribió.

    Se llama **al terminar el turno** y no en la propia tool: el registro de tools usa un destino
    síncrono (que no puede escribir en la sesión async) y así la escritura se agrupa en una sola
    transacción, fuera del camino crítico de la respuesta. La auditoría no puede hacer fallar un
    turno, así que quien llama decide qué hacer si esto lanza.
    """
    if not entradas:
        return 0

    filas = [
        AuditoriaTool(
            request_id=entrada.request_id or "sin-request-id",
            conversacion_id=entrada.conversacion_id or conversacion_id,
            username=entrada.username,
            tool=entrada.tool,
            parametros=dict(entrada.parametros or {}),
            filas=entrada.filas,
            ms=entrada.ms,
            ok=entrada.ok,
            error=entrada.error,
        )
        for entrada in entradas
    ]
    sesion.add_all(filas)
    await sesion.flush()
    _registro.info(
        "auditoria_registrada",
        entradas=len(filas),
        request_id=filas[0].request_id,
        conversacion_id=str(filas[0].conversacion_id) if filas[0].conversacion_id else None,
    )
    return len(filas)


async def listar(
    sesion: AsyncSession,
    username: str,
    *,
    tool: str | None = None,
    conversacion_id: uuid.UUID | None = None,
    limite: int = 100,
) -> list[dict[str, Any]]:
    """Ejecuciones del usuario, de la más reciente a la más antigua."""
    consulta = (
        select(AuditoriaTool)
        .where(AuditoriaTool.username == username)
        .order_by(AuditoriaTool.id.desc())
        .limit(max(1, limite))
    )
    if tool:
        consulta = consulta.where(AuditoriaTool.tool == tool)
    if conversacion_id is not None:
        consulta = consulta.where(AuditoriaTool.conversacion_id == conversacion_id)
    filas = (await sesion.execute(consulta)).scalars()
    return [_a_dict(fila) for fila in filas]


async def borrar(
    sesion: AsyncSession,
    username: str,
    *,
    antes_de: datetime | None = None,
) -> int:
    """Borra la auditoría del usuario (toda o la anterior a una fecha) y devuelve cuántas borró.

    Dos usos: el usuario pide que se borre su rastro (`04_SEGURIDAD §8`) y la retención por
    antigüedad (`antes_de`).
    """
    consulta = delete(AuditoriaTool).where(AuditoriaTool.username == username)
    if antes_de is not None:
        consulta = consulta.where(AuditoriaTool.creado_en < antes_de)
    resultado = await sesion.execute(consulta)
    return int(resultado.rowcount) if isinstance(resultado, CursorResult) else 0


async def borrar_anteriores_a(sesion: AsyncSession, *, dias: int) -> int:
    """Retención: borra la auditoría de **todos** los usuarios anterior a `dias` (tarea periódica).

    Es la única operación de este módulo que no filtra por usuario, y es deliberado: la retención
    es una política del sistema, no una consulta de un usuario. No devuelve ni usa datos de nadie.
    """
    limite = datetime.now(UTC) - timedelta(days=max(1, dias))
    resultado = await sesion.execute(delete(AuditoriaTool).where(AuditoriaTool.creado_en < limite))
    borradas = int(resultado.rowcount) if isinstance(resultado, CursorResult) else 0
    if borradas:
        _registro.info("auditoria_purgada", filas=borradas, dias=dias)
    return borradas


async def resumen_por_tool(
    sesion: AsyncSession,
    *,
    desde: datetime,
    hasta: datetime | None = None,
    username: str | None = None,
) -> list[dict[str, Any]]:
    """Rendimiento por tool en el periodo: llamadas, errores y latencias (T7.2).

    Devuelve **métricas agregadas**, no datos de negocio: cuántas veces se llamó a cada tool,
    cuántas fallaron, los percentiles de latencia, el máximo, las filas devueltas y cuántos turnos
    distintos usaron esa tool. Con eso se decide qué optimizar (y se detecta una tool que empieza
    a fallar) sin leer una sola respuesta de nadie.

    Como `borrar_anteriores_a`, **no filtra por usuario**: es un informe operativo del sistema, no
    una consulta de un usuario. Los percentiles los calcula PostgreSQL (`percentile_cont`), que es
    donde están los datos: traerlos para calcularlos en Python no escalaría.

    `username` existe para poder **acotar el informe a un usuario** —el piloto mide a cuatro— y,
    sobre todo, para que las pruebas puedan mirar **sus propios** datos en lugar del agregado
    global: cuando el bot tiene uso real, un puñado de filas de prueba se diluye entre miles y los
    percentiles dejan de significar lo que la prueba cree (D63).
    """
    consulta = (
        select(
            AuditoriaTool.tool,
            func.count().label("llamadas"),
            func.sum(case((AuditoriaTool.ok.is_(False), 1), else_=0)).label("errores"),
            func.percentile_cont(0.5).within_group(AuditoriaTool.ms).label("ms_p50"),
            func.percentile_cont(0.95).within_group(AuditoriaTool.ms).label("ms_p95"),
            func.max(AuditoriaTool.ms).label("ms_max"),
            func.sum(AuditoriaTool.filas).label("filas"),
            func.count(func.distinct(AuditoriaTool.conversacion_id)).label("turnos"),
        )
        .where(AuditoriaTool.creado_en >= desde)
        .group_by(AuditoriaTool.tool)
    )
    if hasta is not None:
        consulta = consulta.where(AuditoriaTool.creado_en < hasta)
    if username is not None:
        consulta = consulta.where(AuditoriaTool.username == username)
    filas = (await sesion.execute(consulta.order_by(func.count().desc()))).all()
    return [
        {
            "tool": str(fila.tool),
            "llamadas": int(fila.llamadas or 0),
            "errores": int(fila.errores or 0),
            "ms_p50": float(fila.ms_p50 or 0),
            "ms_p95": float(fila.ms_p95 or 0),
            "ms_max": int(fila.ms_max or 0),
            "filas": int(fila.filas or 0),
            "turnos": int(fila.turnos or 0),
        }
        for fila in filas
    ]


async def resumen_de_turnos(
    sesion: AsyncSession, *, desde: datetime, hasta: datetime | None = None
) -> dict[str, int]:
    """Cuántas ejecuciones de tool hubo, en cuántos turnos y cuántas fallaron.

    Cuenta por `request_id` distinto, que es la unidad de turno (una pregunta del usuario).
    """
    consulta = select(
        func.count().label("ejecuciones"),
        func.count(func.distinct(AuditoriaTool.request_id)).label("turnos"),
        func.sum(case((AuditoriaTool.ok.is_(False), 1), else_=0)).label("errores"),
    ).where(AuditoriaTool.creado_en >= desde)
    if hasta is not None:
        consulta = consulta.where(AuditoriaTool.creado_en < hasta)
    fila = (await sesion.execute(consulta)).one()
    return {
        "ejecuciones": int(fila.ejecuciones or 0),
        "turnos": int(fila.turnos or 0),
        "errores": int(fila.errores or 0),
    }
