"""Lectura y escritura del contexto de negocio por formulario (T10.1, RF-25/RF-26/D78).

**Dos velocidades, y de ahí el diseño.** El **turno** lee el contexto desde la **caché en proceso**
(`terminos`, `reglas`): son funciones síncronas porque viven en el camino síncrono del catálogo y
del prompt, mientras que PostgreSQL se consulta en asíncrono en todo el proyecto —consultar la base
desde ahí obligaría a bloquear el bucle de eventos o a duplicar el cliente—. La **administración**
escribe en PostgreSQL y **invalida** la caché en la misma operación, así que un cambio se ve en el
turno siguiente; el TTL solo cubre un cambio hecho por SQL a mano.

El contexto es dato del **formulario**, no del usuario: por eso las funciones de escritura exigen el
`username` del administrador (queda en el historial) y ninguna filtra por usuario.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import CursorResult, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.catalog.contexto import (
    MAXIMO_POR_FORMULARIO,
    ContextoInvalido,
    EntradaDeContexto,
    EntradaDeContextoNoEncontrada,
    validar,
)
from app.core.cache import TTLCache
from app.db.models import ContextoFormulario, ContextoFormularioHistorial

#: Entradas por formulario en memoria. Es un dato pequeño (vocabulario y reglas) y cambia poco.
_cache: TTLCache[int, tuple[EntradaDeContexto, ...]] = TTLCache(600.0, max_entries=64)


def entradas(cod_form: int) -> tuple[EntradaDeContexto, ...]:
    """Contexto activo del formulario, desde la caché (vacío si aún no se ha cargado).

    Devuelve vacío —y no un error— cuando no hay nada cargado: un formulario sin contexto se
    comporta **exactamente** como antes de la Fase 10 (RF-25).
    """
    return _cache.get(cod_form) or ()


def terminos(cod_form: int) -> tuple[EntradaDeContexto, ...]:
    """Entradas que alimentan la búsqueda de campos (no van al prompt)."""
    return tuple(entrada for entrada in entradas(cod_form) if entrada.es_termino)


def esta_cargado(cod_form: int) -> bool:
    """¿Se ha consultado ya el contexto de este formulario en este proceso?

    `entradas()` devuelve vacío tanto si el formulario **no tiene** contexto como si **aún no se
    ha mirado**; sin esta distinción el turno pagaría una consulta a PostgreSQL por formulario y
    TTL (T10.3). Tras `refrescar`, un formulario sin filas queda marcado con una tupla vacía.
    """
    return _cache.get(cod_form) is not None


def reglas(cod_form: int) -> tuple[EntradaDeContexto, ...]:
    """Entradas de texto para el prompt, ya ordenadas por prioridad."""
    return tuple(entrada for entrada in entradas(cod_form) if not entrada.es_termino)


def guardar_en_cache(cod_form: int, filas: Sequence[EntradaDeContexto]) -> None:
    """Deja el contexto de un formulario en la caché (lo usa el refresco y las pruebas)."""
    _cache.set(cod_form, tuple(filas))


def invalidar(cod_form: int | None = None) -> None:
    """Tira la caché de un formulario (o toda). Se llama en cada cambio del contexto."""
    _cache.invalidate(cod_form)


async def refrescar(sesion: AsyncSession, *, cod_form: int | None = None) -> int:
    """Recarga la caché desde PostgreSQL. Devuelve cuántos formularios se cargaron.

    Si `cod_form` es `None` se recargan **todos** los formularios con contexto activo (lo usa el
    arranque); con un `cod_form`, solo ese.
    """
    consulta = (
        select(ContextoFormulario)
        .where(ContextoFormulario.activo.is_(True))
        .order_by(ContextoFormulario.cod_form, ContextoFormulario.prioridad)
    )
    if cod_form is not None:
        consulta = consulta.where(ContextoFormulario.cod_form == cod_form)

    por_formulario: dict[int, list[EntradaDeContexto]] = {}
    for fila in (await sesion.execute(consulta)).scalars():
        por_formulario.setdefault(fila.cod_form, []).append(_a_entrada(fila))

    if cod_form is not None and cod_form not in por_formulario:
        guardar_en_cache(cod_form, ())
        return 1
    for numero, entradas_del_formulario in por_formulario.items():
        guardar_en_cache(numero, entradas_del_formulario)
    return len(por_formulario)


async def listar(
    sesion: AsyncSession,
    cod_form: int,
    *,
    incluir_inactivos: bool = False,
    tipo: str | None = None,
) -> list[dict[str, Any]]:
    """Entradas del formulario, de mayor a menor prioridad (lo que muestra la pantalla)."""
    consulta = (
        select(ContextoFormulario)
        .where(ContextoFormulario.cod_form == cod_form)
        .order_by(ContextoFormulario.prioridad, ContextoFormulario.tipo, ContextoFormulario.clave)
    )
    if not incluir_inactivos:
        consulta = consulta.where(ContextoFormulario.activo.is_(True))
    if tipo:
        consulta = consulta.where(ContextoFormulario.tipo == tipo)
    return [_a_dict(fila) for fila in (await sesion.execute(consulta)).scalars()]


async def crear(
    sesion: AsyncSession,
    *,
    cod_form: int,
    tipo: str,
    clave: str,
    valor: str,
    username: str,
    campo: str | None = None,
    prioridad: int = 100,
) -> uuid.UUID:
    """Alta de una entrada (validada) con su registro en el historial.

    Valida aquí y no solo en la API porque el repositorio es también la puerta de los scripts y de
    las migraciones de datos: si la validación vive en un solo sitio, no puede haber dos verdades.
    """
    entrada = validar(tipo=tipo, clave=clave, valor=valor, campo=campo, prioridad=prioridad)
    activos = await contar_activos(sesion, cod_form)
    if activos >= MAXIMO_POR_FORMULARIO:
        raise ContextoInvalido(
            f"El formulario {cod_form} ya tiene {activos} entradas de contexto "
            f"(el máximo es {MAXIMO_POR_FORMULARIO})."
        )

    fila = ContextoFormulario(
        cod_form=cod_form,
        tipo=entrada.tipo,
        clave=entrada.clave,
        valor=entrada.valor,
        campo=entrada.campo,
        prioridad=entrada.prioridad,
        creado_por=username,
    )
    sesion.add(fila)
    await sesion.flush()
    await _registrar(sesion, fila, operacion="alta", username=username, antes=None)
    await sesion.flush()
    invalidar(cod_form)
    return fila.id


async def actualizar(
    sesion: AsyncSession,
    contexto_id: uuid.UUID,
    *,
    username: str,
    clave: str | None = None,
    valor: str | None = None,
    campo: str | None = None,
    prioridad: int | None = None,
    activo: bool | None = None,
) -> int:
    """Cambia una entrada (validando el resultado) y devuelve el `cod_form` afectado."""
    fila = await sesion.get(ContextoFormulario, contexto_id)
    if fila is None:
        raise EntradaDeContextoNoEncontrada(f"No existe la entrada de contexto {contexto_id}.")

    antes = _a_dict(fila)
    validada = validar(
        tipo=fila.tipo,
        clave=clave if clave is not None else fila.clave,
        valor=valor if valor is not None else fila.valor,
        campo=campo if campo is not None else fila.campo,
        prioridad=prioridad if prioridad is not None else fila.prioridad,
    )
    fila.clave = validada.clave
    fila.valor = validada.valor
    fila.campo = validada.campo
    fila.prioridad = validada.prioridad
    if activo is not None:
        fila.activo = activo
    fila.actualizado_por = username
    fila.actualizado_en = datetime.now(UTC)
    await sesion.flush()
    await _registrar(sesion, fila, operacion="cambio", username=username, antes=antes)
    await sesion.flush()
    invalidar(fila.cod_form)
    return fila.cod_form


async def borrar(sesion: AsyncSession, contexto_id: uuid.UUID, *, username: str) -> int:
    """Elimina una entrada (con su registro en el historial) y devuelve el `cod_form` afectado."""
    fila = await sesion.get(ContextoFormulario, contexto_id)
    if fila is None:
        raise EntradaDeContextoNoEncontrada(f"No existe la entrada de contexto {contexto_id}.")

    cod_form = fila.cod_form
    antes = _a_dict(fila)
    await _registrar(sesion, fila, operacion="baja", username=username, antes=antes)
    await sesion.delete(fila)
    await sesion.flush()
    invalidar(cod_form)
    return cod_form


async def contar_activos(sesion: AsyncSession, cod_form: int) -> int:
    """Cuántas entradas activas tiene el formulario (para el máximo por formulario)."""
    consulta = (
        select(func.count())
        .select_from(ContextoFormulario)
        .where(ContextoFormulario.cod_form == cod_form, ContextoFormulario.activo.is_(True))
    )
    return int(await sesion.scalar(consulta) or 0)


async def resumen_por_formulario(sesion: AsyncSession) -> list[dict[str, Any]]:
    """Cuántas entradas activas tiene cada formulario, por tipo (lo usa `sembrar_contexto`).

    Sirve para responder a la pregunta que deja el vocabulario en base de datos: *¿este formulario
    tiene contexto cargado?* Un formulario **sin filas aquí** no tiene red de vocabulario.
    """
    consulta = (
        select(ContextoFormulario.cod_form, ContextoFormulario.tipo, func.count().label("total"))
        .where(ContextoFormulario.activo.is_(True))
        .group_by(ContextoFormulario.cod_form, ContextoFormulario.tipo)
        .order_by(ContextoFormulario.cod_form, ContextoFormulario.tipo)
    )
    return [
        {"cod_form": int(cod_form), "tipo": str(tipo), "total": int(total)}
        for cod_form, tipo, total in (await sesion.execute(consulta)).all()
    ]


async def historial(
    sesion: AsyncSession, *, cod_form: int | None = None, limite: int = 50
) -> list[dict[str, Any]]:
    """Últimos cambios del contexto, del más reciente al más antiguo (RF-26)."""
    consulta = (
        select(ContextoFormularioHistorial)
        .order_by(ContextoFormularioHistorial.id.desc())
        .limit(max(1, limite))
    )
    if cod_form is not None:
        consulta = consulta.where(ContextoFormularioHistorial.cod_form == cod_form)
    filas = (await sesion.execute(consulta)).scalars()
    return [_a_dict_historial(fila) for fila in filas]


async def borrar_todo(sesion: AsyncSession, cod_form: int) -> int:
    """Elimina el contexto de un formulario (pruebas y borrados masivos). Devuelve cuántas quitó."""
    resultado = await sesion.execute(
        delete(ContextoFormulario).where(ContextoFormulario.cod_form == cod_form)
    )
    invalidar(cod_form)
    return int(resultado.rowcount) if isinstance(resultado, CursorResult) else 0


# ------------------------------------------------------------------ conversión y auditoría


def _a_entrada(fila: ContextoFormulario) -> EntradaDeContexto:
    return EntradaDeContexto(
        tipo=fila.tipo,
        clave=fila.clave,
        valor=fila.valor,
        campo=fila.campo,
        prioridad=fila.prioridad,
    )


def _a_dict(fila: ContextoFormulario) -> dict[str, Any]:
    return {
        "id": str(fila.id),
        "cod_form": fila.cod_form,
        "tipo": fila.tipo,
        "clave": fila.clave,
        "valor": fila.valor,
        "campo": fila.campo,
        "prioridad": fila.prioridad,
        "activo": fila.activo,
        "creado_por": fila.creado_por,
        "creado_en": _iso(fila.creado_en),
        "actualizado_por": fila.actualizado_por,
        "actualizado_en": _iso(fila.actualizado_en),
    }


def _iso(momento: datetime | None) -> str | None:
    """Las fechas van en ISO y no como `datetime`: esto se guarda en JSONB y se devuelve por API."""
    return momento.isoformat() if momento else None


def _a_dict_historial(fila: ContextoFormularioHistorial) -> dict[str, Any]:
    return {
        "id": fila.id,
        "cod_form": fila.cod_form,
        "contexto_id": str(fila.contexto_id),
        "operacion": fila.operacion,
        "antes": fila.antes,
        "despues": fila.despues,
        "username": fila.username,
        "creado_en": _iso(fila.creado_en),
    }


async def _registrar(
    sesion: AsyncSession,
    fila: ContextoFormulario,
    *,
    operacion: str,
    username: str,
    antes: dict[str, Any] | None,
) -> None:
    """Añade la fila de historial del cambio (RF-26)."""
    sesion.add(
        ContextoFormularioHistorial(
            cod_form=fila.cod_form,
            contexto_id=fila.id,
            operacion=operacion,
            antes=antes,
            despues=None if operacion == "baja" else _a_dict(fila),
            username=username,
        )
    )
