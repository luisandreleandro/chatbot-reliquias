"""Dependencias FastAPI: configuración, claims, `UserContext` y sesión de PostgreSQL (T2.3, T4.2c).

Las dependencias que tocan SQL Server se declaran **síncronas** para que FastAPI las ejecute en su
*threadpool* y no bloqueen el bucle de eventos. Las de PostgreSQL son asíncronas y cierran la
sesión al terminar la petición.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import Engine
from sqlalchemy.ext.asyncio import AsyncSession

from app.artifacts.store import AlmacenDeArtefactos
from app.config import Settings, get_settings
from app.core.auth import Claims, decode_token, extraer_token
from app.core.errors import NoAutenticado
from app.db.mssql import get_engine
from app.db.pg import sesion_de_pg
from app.memory.long_term import MemoriaDeUsuario
from app.security.gate import UserContext, load_user_context


def get_settings_dep() -> Settings:
    """Configuración del proceso."""
    return get_settings()


def get_engine_dep() -> Engine:
    """Engine compartido de SQL Server (solo lectura)."""
    return get_engine()


def get_claims(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings_dep)],
) -> Claims:
    """Valida el JWT de la petición (o usa el usuario de desarrollo si está habilitado)."""
    if settings.auth_disabled:
        if not settings.is_dev:
            raise NoAutenticado("AUTH_DISABLED solo está permitido con ENV=dev.")
        return Claims(
            username=settings.dev_username, es_aprobador=False, es_admin=settings.dev_admin
        )

    token = extraer_token(request.headers.get("Authorization"))
    return decode_token(token, settings)


def get_user_context(
    claims: Annotated[Claims, Depends(get_claims)],
    engine: Annotated[Engine, Depends(get_engine_dep)],
) -> UserContext:
    """Construye el `UserContext` (valida la puerta `cUsaChatbot`; 403 si no pasa)."""
    return load_user_context(
        claims.username,
        es_aprobador=claims.es_aprobador,
        es_admin=claims.es_admin,
        engine=engine,
    )


def get_admin_context(contexto: DependeDeContexto) -> UserContext:
    """Contexto del usuario exigiendo el rol de administrador del contexto (RF-26/D82).

    Se apoya en `DependeDeContexto`: el rol **no** exime de la puerta `cUsaChatbot='1'`
    (decisión del equipo, D82).
    """
    contexto.exigir_admin()
    return contexto


DependeDeContexto = Annotated[UserContext, Depends(get_user_context)]
DependeDeAdmin = Annotated[UserContext, Depends(get_admin_context)]
DependeDeSettings = Annotated[Settings, Depends(get_settings_dep)]
DependeDeEngine = Annotated[Engine, Depends(get_engine_dep)]


async def get_sesion_pg(
    settings: Annotated[Settings, Depends(get_settings_dep)],
) -> AsyncIterator[AsyncSession]:
    """Sesión de PostgreSQL para la petición: `commit` al terminar, `rollback` si algo falla."""
    async with sesion_de_pg(settings) as sesion:
        yield sesion


DependeDeSesionPg = Annotated[AsyncSession, Depends(get_sesion_pg)]


def get_memoria(
    contexto: DependeDeContexto,
    sesion: DependeDeSesionPg,
    settings: Annotated[Settings, Depends(get_settings_dep)],
) -> MemoriaDeUsuario:
    """Memoria de largo plazo del usuario autenticado (siempre con su `username`).

    Se le inyectan los embeddings y el cliente del índice vectorial; si `VECTOR_ENABLED` está
    apagado, la memoria funciona igual con el índice trigram de PostgreSQL (D14).
    """
    from app.llm import embeddings as cliente_de_embeddings
    from app.vector import qdrant as indice

    return MemoriaDeUsuario(
        sesion,
        settings,
        username=contexto.username,
        embeddings=cliente_de_embeddings.get_cliente(settings),
        vector=indice.get_cliente(settings) if settings.vector_enabled else None,
    )


DependeDeMemoria = Annotated[MemoriaDeUsuario, Depends(get_memoria)]


def get_almacen(
    contexto: DependeDeContexto,
    sesion: DependeDeSesionPg,
    settings: Annotated[Settings, Depends(get_settings_dep)],
) -> AlmacenDeArtefactos:
    """Almacén de artefactos del usuario autenticado (siempre con su `username`)."""
    return AlmacenDeArtefactos(sesion, settings, username=contexto.username)


DependeDeAlmacen = Annotated[AlmacenDeArtefactos, Depends(get_almacen)]
