"""Migración y modelos de PostgreSQL contra el `postgres` del compose (T4.1).

La fixture `migrado` (en `tests/conftest.py`) aplica `alembic upgrade head` de verdad; aquí se
comprueba que el esquema queda completo (tablas, extensión `pg_trgm`, índice GIN) y que los
modelos funcionan sin SQL a mano. Todo termina en `rollback`: la base de desarrollo no se ensucia.

Se **salta** si PostgreSQL no escucha (misma política que las pruebas de SQL Server): así
`tasks.ps1 check` sigue funcionando sin Docker levantado.
"""

from __future__ import annotations

import uuid

import pytest
import sqlalchemy as sa
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy.ext.asyncio import AsyncEngine

from app.config import Settings
from app.db import models
from app.db.pg import pg_disponible, sesion_de_pg

pytestmark = [pytest.mark.integration]

ESQUEMA_MINIMO = (
    "conversacion",
    "mensaje",
    "memoria_usuario",
    "artefacto",
    "auditoria_tool",
    "feedback",
    "contexto_formulario",
    "contexto_formulario_historial",
)


class TestMigracion:
    """El esquema que deja Alembic es el que describe `02_DISENO §7`."""

    async def test_quedan_las_tablas_del_diseno(self, pg_engine: AsyncEngine) -> None:
        async with pg_engine.connect() as conexion:
            tablas = await conexion.run_sync(lambda c: set(sa.inspect(c).get_table_names()))

        assert set(ESQUEMA_MINIMO) <= tablas
        assert "alembic_version" in tablas

    async def test_la_extension_pg_trgm_esta_instalada(self, pg_engine: AsyncEngine) -> None:
        async with pg_engine.connect() as conexion:
            extension = await conexion.scalar(
                sa.text("SELECT extname FROM pg_extension WHERE extname = 'pg_trgm'")
            )

        assert extension == "pg_trgm", "el índice GIN de memoria_usuario la necesita"

    async def test_el_indice_trigram_es_gin(self, pg_engine: AsyncEngine) -> None:
        async with pg_engine.connect() as conexion:
            definicion = await conexion.scalar(
                sa.text(
                    "SELECT indexdef FROM pg_indexes "
                    "WHERE indexname = 'ix_memoria_usuario_texto_trgm'"
                )
            )

        assert definicion is not None
        assert "USING gin" in definicion and "gin_trgm_ops" in definicion

    async def test_la_revision_aplicada_es_la_cabeza(self, pg_engine: AsyncEngine) -> None:
        esperada = ScriptDirectory.from_config(Config("alembic.ini")).get_current_head()
        async with pg_engine.connect() as conexion:
            version = await conexion.scalar(sa.text("SELECT version_num FROM alembic_version"))

        assert version == esperada, f"la base de datos debería estar en {esperada}"

    async def test_postgres_responde(self, migrado: Settings) -> None:
        assert await pg_disponible(migrado) is True


class TestEscrituraYLectura:
    """Los modelos se pueden usar tal cual (sin SQL a mano)."""

    async def test_ciclo_completo_de_una_conversacion(self, migrado: Settings) -> None:
        identificador = uuid.uuid4()
        async with sesion_de_pg(migrado) as sesion:
            sesion.add(
                models.Conversacion(
                    id=identificador,
                    username="prueba@dominio.pe",
                    cod_form_defecto=1092,
                    estado={"correlativo": "COM1000000011"},
                )
            )
            await sesion.flush()
            sesion.add(
                models.Mensaje(
                    conversacion_id=identificador,
                    rol="user",
                    contenido="¿Cuántos rechazados hay?",
                )
            )
            sesion.add(
                models.MemoriaUsuario(
                    username="prueba@dominio.pe",
                    tipo="preferencia",
                    texto="Prefiere el formulario 1092",
                    importancia=2,
                )
            )
            sesion.add(
                models.AuditoriaTool(
                    request_id="req-prueba",
                    conversacion_id=identificador,
                    username="prueba@dominio.pe",
                    tool="contar_registros_estado",
                    parametros={"estado": "RECHAZADO"},
                    filas=1,
                    ms=1234,
                    ok=True,
                )
            )
            await sesion.flush()

            guardado = await sesion.get(models.Conversacion, identificador)
            assert guardado is not None
            assert guardado.estado == {"correlativo": "COM1000000011"}
            # `creada_en` y `actualizada_en` las pone la base de datos.
            assert guardado.creada_en is not None
            assert guardado.actualizada_en is not None

            # Nada de esto debe quedar en la base de desarrollo.
            await sesion.rollback()

        async with sesion_de_pg(migrado) as sesion:
            assert await sesion.get(models.Conversacion, identificador) is None

    async def test_los_borrados_en_cascada_funcionan(self, migrado: Settings) -> None:
        identificador = uuid.uuid4()
        async with sesion_de_pg(migrado) as sesion:
            sesion.add(models.Conversacion(id=identificador, username="prueba@dominio.pe"))
            sesion.add(
                models.Mensaje(conversacion_id=identificador, rol="assistant", contenido="Hola")
            )
            await sesion.flush()
            await sesion.execute(
                sa.text("DELETE FROM conversacion WHERE id = :id"), {"id": identificador}
            )
            restantes = await sesion.scalar(
                sa.text("SELECT COUNT(*) FROM mensaje WHERE conversacion_id = :id"),
                {"id": identificador},
            )

            assert restantes == 0, "los mensajes se van con la conversación"
            await sesion.rollback()
