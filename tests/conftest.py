"""Fixtures compartidas.

Las pruebas unitarias no tocan servicios externos; las marcadas `integration` usan la
`DATABASE_CHK_URL` del `.env` (SQL Server) o la `PG_DSN` (PostgreSQL) y se **saltan** si no están
configuradas o no hay conectividad.
"""

from __future__ import annotations

import socket
from collections.abc import AsyncIterator, Iterator
from urllib.parse import urlsplit

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.catalog import prewarm
from app.config import Settings, get_settings
from app.db.mssql import dispose_engine, get_engine
from app.db.pg import dispose_pg, get_pg_engine, get_session_factory


@pytest.fixture(scope="session")
def settings() -> Settings:
    """Configuración del proceso (lee `.env`)."""
    return get_settings()


@pytest.fixture(scope="session")
def username(settings: Settings) -> str:
    """Usuario de prueba con `cUsaChatbot='1'`."""
    return settings.dev_username


@pytest.fixture(scope="session")
def sqlserver(settings: Settings) -> Iterator[Engine]:
    """Engine contra SQL Server real; salta la prueba si no hay conectividad."""
    if not settings.database_chk_url.get_secret_value():
        pytest.skip("DATABASE_CHK_URL no configurada")

    engine = get_engine(settings)
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1")).scalar()
    except Exception as exc:
        pytest.skip(f"SQL Server no accesible: {type(exc).__name__}")

    yield engine
    dispose_engine()


# --------------------------------------------------------------- PostgreSQL (Fase 4)


def _puerto_de_pg(settings: Settings) -> tuple[str, int]:
    url = urlsplit(settings.pg_dsn.get_secret_value())
    return url.hostname or "localhost", url.port or 5432


def _pg_escucha(settings: Settings) -> bool:
    """¿Hay algo escuchando en el puerto de PostgreSQL? (sin cargar el driver)."""
    host, puerto = _puerto_de_pg(settings)
    try:
        with socket.create_connection((host, puerto), timeout=2):
            return True
    except OSError:
        return False


@pytest.fixture(scope="session")
def postgres(settings: Settings) -> Settings:
    """Configuración con PostgreSQL accesible; salta la prueba si no lo está."""
    if not _pg_escucha(settings):
        pytest.skip("PostgreSQL no está levantado (docker compose up -d postgres)")
    return settings


@pytest.fixture(scope="session")
def migrado(postgres: Settings) -> Settings:
    """Aplica las migraciones de Alembic una sola vez por sesión de pruebas."""
    command.upgrade(Config("alembic.ini"), "head")
    return postgres


@pytest.fixture
async def pg_engine(migrado: Settings) -> AsyncIterator[AsyncEngine]:
    """Motor async por prueba (la pool se cierra al terminar, ver `_cerrar_pg`)."""
    yield get_pg_engine(migrado)


@pytest.fixture(autouse=True)
async def _cerrar_pg() -> AsyncIterator[None]:
    """Cierra la pool de PostgreSQL al terminar **cada** prueba.

    pytest-asyncio crea un bucle de eventos por prueba y el motor guarda conexiones atadas al
    bucle que las creó: reutilizarlo en la siguiente prueba revienta con «Event loop is closed».
    En producción hay un solo bucle, así que el motor se construye una vez. Es autouse para que
    ninguna prueba que use PostgreSQL directamente (sin las fixtures) deje el motor sucio.
    """
    yield
    await dispose_pg()


@pytest.fixture(autouse=True)
def _precalentamiento_controlado(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Desactiva el precalentamiento del catálogo salvo en sus propias pruebas (T4.6).

    La API lo lanza en el `lifespan`, y muchas pruebas arrancan la aplicación (`TestClient`): con
    el precalentamiento activo, cada arranque consultaría PostgreSQL y cargaría el catálogo de
    hasta diez usuarios contra SQL Server. Sus pruebas (`test_catalog_prewarm*`) sí lo ejecutan de
    verdad, que es donde interesa medirlo.
    """
    if "prewarm" in request.node.nodeid:
        return

    async def _nada(*_: object, **__: object) -> prewarm.ResultadoDePrecalentamiento:
        return prewarm.ResultadoDePrecalentamiento()

    monkeypatch.setattr(prewarm, "precalentar", _nada)


@pytest.fixture(autouse=True)
def _cuota_de_la_api_limpia() -> Iterator[None]:
    """Reinicia la cuota de la API antes de **cada** prueba (T10.4).

    La cuota cuenta por `username` y, sin token, por **IP**; las pruebas hablan con la aplicación
    sin `Authorization`, así que **todas** comparten la misma clave y las 30 peticiones por minuto
    se agotan entre archivos. Sin este reinicio, los fallos aparecen como 429 en pruebas que no
    tienen nada que ver con la cuota (pasó al añadir `test_api_admin.py`, que consume el cupo que
    luego necesitaba `test_api_chat.py`). `tests/unit/test_api_limites.py` ajusta el límite en cada
    prueba; esto solo garantiza que todas empiecen con el contador a cero.
    """
    from app.main import app

    app.state.limite.reiniciar()
    yield


@pytest.fixture
async def sesion_pg(migrado: Settings) -> AsyncIterator[AsyncSession]:
    """Sesión async contra PostgreSQL; al terminar deshace lo escrito."""
    sesion = get_session_factory(migrado)()
    try:
        yield sesion
        await sesion.rollback()
    finally:
        await sesion.close()
