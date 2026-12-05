"""Entorno de Alembic (async) para PostgreSQL.

El DSN se lee de la configuración de la aplicación (`PG_DSN`), así que la misma variable sirve
para la API, los scripts y las migraciones. La comparación de tipos se deja al criterio de
Alembic para que no genere ruido al detectar cambios.
"""

from __future__ import annotations

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.ext.asyncio import async_engine_from_config

from app.config import get_settings
from app.db.models import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

#: Metadatos que Alembic compara con la base de datos (`--autogenerate`).
target_metadata = Base.metadata


def _url() -> str:
    """DSN de PostgreSQL, tomado del entorno (nunca del `alembic.ini`)."""
    return get_settings().pg_dsn.get_secret_value()


def run_migrations_offline() -> None:
    """Genera el SQL sin conectarse (`alembic upgrade head --sql`)."""
    context.configure(
        url=_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def _configurar(conexion: object) -> None:
    """Configura el contexto y ejecuta las migraciones **dentro de su transacción**.

    El `with context.begin_transaction()` es imprescindible: sin él los DDL se ejecutan en la
    transacción implícita del `run_sync` y, al cerrar la conexión sin `commit`, PostgreSQL los
    revierte (verificado: la migración «pasaba» y no dejaba ni una tabla).
    """
    context.configure(  # type: ignore[arg-type]
        connection=conexion,
        target_metadata=target_metadata,
        compare_type=True,
        include_schemas=False,
    )
    with context.begin_transaction():
        context.run_migrations()


async def _ejecutar_migraciones_online() -> None:
    configuracion = config.get_section(config.config_ini_section) or {}
    configuracion["sqlalchemy.url"] = _url()
    motor = async_engine_from_config(configuracion, prefix="sqlalchemy.", poolclass=pool.NullPool)
    async with motor.connect() as conexion:
        await conexion.run_sync(_configurar)
    await motor.dispose()


def run_migrations_online() -> None:
    """Aplica las migraciones contra la base de datos configurada."""
    asyncio.run(_ejecutar_migraciones_online())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
