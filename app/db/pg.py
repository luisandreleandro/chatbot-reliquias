"""PostgreSQL: estado del bot (sesiones, memoria, auditoría y artefactos).

Aquí **no** hay datos de negocio: los registros de formularios viven en SQL Server y se leen por
`UFN_FORMITEM` (`app/db/mssql.py`). En PostgreSQL se guarda lo que el bot necesita para
funcionar: conversaciones y mensajes, memoria de largo plazo, auditoría de tools y metadatos de
artefactos (`docs/02_DISENO.md §7`).

Reglas:

1. Es un motor **async** (`asyncpg`): la API es asíncrona y el turno espera a SQL Server dentro
   del mismo bucle de eventos.
2. Toda consulta que devuelva datos de un usuario **filtra por `username`** (RF-24). Los
   repositorios lo imponen; aquí solo se prepara la conexión.
3. El DSN es un secreto (`PG_DSN`): nunca se registra ni aparece en mensajes de error.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.config import Settings, get_settings

_engine: AsyncEngine | None = None
_factory: async_sessionmaker[AsyncSession] | None = None


def get_pg_engine(settings: Settings | None = None) -> AsyncEngine:
    """Motor async contra PostgreSQL, construido en el primer uso.

    Se cachea a nivel de proceso (una sola pool por proceso, como el motor de SQL Server) y se
    crea con `pool_pre_ping` para que un contenedor reiniciado no devuelva conexiones muertas.
    """
    global _engine
    if _engine is None:
        configuracion = settings or get_settings()
        _engine = create_async_engine(
            configuracion.pg_dsn.get_secret_value(),
            pool_pre_ping=True,
            pool_size=5,
            max_overflow=5,
            echo=False,
        )
    return _engine


def get_session_factory(settings: Settings | None = None) -> async_sessionmaker[AsyncSession]:
    """Fábrica de sesiones (`async with factory() as sesion`)."""
    global _factory
    if _factory is None:
        _factory = async_sessionmaker(
            bind=get_pg_engine(settings),
            expire_on_commit=False,
            autoflush=False,
        )
    return _factory


@asynccontextmanager
async def sesion_de_pg(settings: Settings | None = None) -> AsyncIterator[AsyncSession]:
    """Sesión con `commit`/`rollback` automáticos (uso en scripts y pruebas)."""
    factory = get_session_factory(settings)
    async with factory() as sesion:
        try:
            yield sesion
            await sesion.commit()
        except Exception:
            await sesion.rollback()
            raise


async def pg_disponible(settings: Settings | None = None) -> bool:
    """¿PostgreSQL responde? (lo usa `/ready`, nunca lanza)."""
    try:
        engine = get_pg_engine(settings)
        async with engine.connect() as conexion:
            await conexion.execute(text("SELECT 1"))
    except Exception:  # pragma: no cover - depende del entorno
        return False
    return True


async def dispose_pg() -> None:
    """Cierra la pool (lifespan de la aplicación y pruebas)."""
    global _engine, _factory
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _factory = None
