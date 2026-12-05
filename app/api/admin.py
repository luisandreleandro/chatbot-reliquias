"""Administración del contexto de negocio por formulario (T10.4, RF-26/D82).

Cuatro verbos sobre `contexto_formulario` más el historial, **solo** para un usuario con el rol de
administrador: el claim `isAdmin` del JWT **y** la puerta `cUsaChatbot='1'` (D82). La validación es
la misma que usa el repositorio (`app.catalog.contexto.validar`), así que un contexto que entra por
la API es exactamente el que el turno del chat va a leer: no hay dos verdades.

El chat **no** expone esta información; el usuario final solo percibe su efecto en las respuestas.
Un administrador puede tocar **cualquier formulario que exista** (el contexto es del formulario, no
del usuario), y por eso el formulario se valida contra `FORMULARIO`, no contra los habilitados del
que administra.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal, TypeAlias

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine

from app.api.deps import DependeDeAdmin, DependeDeEngine, DependeDeSesionPg
from app.catalog.contexto import (
    LARGO_MAXIMO_CLAVE,
    LARGO_MAXIMO_VALOR,
    PRIORIDAD_MAXIMA,
    PRIORIDAD_MINIMA,
    PRIORIDAD_POR_DEFECTO,
    ContextoInvalido,
    EntradaDeContextoNoEncontrada,
)
from app.catalog.service import formulario_existe
from app.core.errors import ErrorDeContexto, NoEncontrado
from app.db import contexto_repo

router = APIRouter(prefix="/v1/admin", tags=["admin-contexto"])

#: Tipos admitidos (los mismos que valida `app.catalog.contexto`, aquí para el contrato OpenAPI).
TipoDeContexto: TypeAlias = Literal["sinonimo", "termino", "regla", "asuncion"]

#: Tope del historial que se puede pedir de una vez.
MAX_HISTORIAL = 200


class EntradaDeContextoIn(BaseModel):
    """Alta de una entrada de contexto.

    `clave` es lo que dice el usuario (para un término) o el título corto de la regla; `valor` son
    las palabras que usa el catálogo o el texto de la regla; `campo` ancla un término a **un** campo
    concreto (opcional).
    """

    model_config = ConfigDict(extra="forbid")

    tipo: TipoDeContexto
    clave: str = Field(min_length=1, max_length=LARGO_MAXIMO_CLAVE)
    valor: str = Field(min_length=1, max_length=LARGO_MAXIMO_VALOR)
    campo: str | None = Field(default=None, max_length=LARGO_MAXIMO_CLAVE)
    prioridad: int = Field(default=PRIORIDAD_POR_DEFECTO, ge=PRIORIDAD_MINIMA, le=PRIORIDAD_MAXIMA)


class EntradaDeContextoPatch(BaseModel):
    """Cambio parcial: solo se toca lo que venga en el cuerpo.

    `campo` no se puede **vaciar** desde aquí (omitirlo significa «no cambiar»); para quitar el
    ancla de un término, se da de baja la entrada y se crea sin `campo`.
    """

    model_config = ConfigDict(extra="forbid")

    clave: str | None = Field(default=None, min_length=1, max_length=LARGO_MAXIMO_CLAVE)
    valor: str | None = Field(default=None, min_length=1, max_length=LARGO_MAXIMO_VALOR)
    campo: str | None = Field(default=None, max_length=LARGO_MAXIMO_CLAVE)
    prioridad: int | None = Field(default=None, ge=PRIORIDAD_MINIMA, le=PRIORIDAD_MAXIMA)
    activo: bool | None = None


def _exigir_formulario(cod_form: int, engine: Engine) -> None:
    """El formulario tiene que existir y estar activo (el alcance es «cualquiera que exista»)."""
    if not formulario_existe(cod_form, engine=engine):
        raise NoEncontrado(f"No existe el formulario {cod_form}.")


@router.get("/formularios/{cod_form}/contexto", summary="Contexto del formulario (admin)")
async def listar(
    cod_form: int,
    admin: DependeDeAdmin,
    sesion: DependeDeSesionPg,
    engine: DependeDeEngine,
    incluir_inactivos: Annotated[
        bool, Query(description="Incluye las entradas desactivadas.")
    ] = False,
    tipo: Annotated[TipoDeContexto | None, Query(description="Filtra por tipo de entrada.")] = None,
) -> dict[str, Any]:
    """Entradas de contexto del formulario, de mayor a menor prioridad (lo que ve la pantalla)."""
    _exigir_formulario(cod_form, engine)
    entradas = await contexto_repo.listar(
        sesion, cod_form, incluir_inactivos=incluir_inactivos, tipo=tipo
    )
    return {"cod_form": cod_form, "total": len(entradas), "entradas": entradas}


@router.post(
    "/formularios/{cod_form}/contexto",
    summary="Alta de una entrada de contexto (admin)",
    status_code=status.HTTP_201_CREATED,
)
async def crear(
    cod_form: int,
    cuerpo: EntradaDeContextoIn,
    admin: DependeDeAdmin,
    sesion: DependeDeSesionPg,
    engine: DependeDeEngine,
) -> dict[str, Any]:
    """Da de alta una entrada (validada) con su registro en el historial."""
    _exigir_formulario(cod_form, engine)
    try:
        contexto_id = await contexto_repo.crear(
            sesion,
            cod_form=cod_form,
            tipo=cuerpo.tipo,
            clave=cuerpo.clave,
            valor=cuerpo.valor,
            campo=cuerpo.campo,
            prioridad=cuerpo.prioridad,
            username=admin.username,
        )
    except ContextoInvalido as exc:
        raise ErrorDeContexto(str(exc)) from exc
    return {"id": str(contexto_id), "cod_form": cod_form}


@router.patch("/contexto/{contexto_id}", summary="Cambio de una entrada de contexto (admin)")
async def actualizar(
    contexto_id: uuid.UUID,
    cuerpo: EntradaDeContextoPatch,
    admin: DependeDeAdmin,
    sesion: DependeDeSesionPg,
) -> dict[str, Any]:
    """Cambia una entrada (validando el resultado) y deja el antes/después en el historial."""
    try:
        cod_form = await contexto_repo.actualizar(
            sesion,
            contexto_id,
            username=admin.username,
            clave=cuerpo.clave,
            valor=cuerpo.valor,
            campo=cuerpo.campo,
            prioridad=cuerpo.prioridad,
            activo=cuerpo.activo,
        )
    except EntradaDeContextoNoEncontrada as exc:
        raise NoEncontrado(str(exc)) from exc
    except ContextoInvalido as exc:
        raise ErrorDeContexto(str(exc)) from exc
    return {"id": str(contexto_id), "cod_form": cod_form}


@router.delete("/contexto/{contexto_id}", summary="Baja de una entrada de contexto (admin)")
async def borrar(
    contexto_id: uuid.UUID,
    admin: DependeDeAdmin,
    sesion: DependeDeSesionPg,
) -> dict[str, Any]:
    """Elimina una entrada; la baja queda registrada en el historial del formulario."""
    try:
        cod_form = await contexto_repo.borrar(sesion, contexto_id, username=admin.username)
    except EntradaDeContextoNoEncontrada as exc:
        raise NoEncontrado(str(exc)) from exc
    return {"id": str(contexto_id), "cod_form": cod_form}


@router.get("/formularios/{cod_form}/contexto/historial", summary="Historial de cambios (admin)")
async def historial(
    cod_form: int,
    admin: DependeDeAdmin,
    sesion: DependeDeSesionPg,
    engine: DependeDeEngine,
    limite: Annotated[int, Query(ge=1, le=MAX_HISTORIAL)] = 50,
) -> dict[str, Any]:
    """Últimos cambios del formulario, del más reciente al más antiguo (RF-26)."""
    _exigir_formulario(cod_form, engine)
    cambios = await contexto_repo.historial(sesion, cod_form=cod_form, limite=limite)
    return {"cod_form": cod_form, "total": len(cambios), "cambios": cambios}
