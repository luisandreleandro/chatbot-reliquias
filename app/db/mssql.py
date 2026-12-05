"""Acceso de solo lectura a SQL Server (`BDCHK_FORMUFACIL`).

Reglas (ver `docs/04_SEGURIDAD.md`):

1. Solo se permiten consultas `SELECT` / `WITH`, **una sola sentencia**.
2. El usuario SQL debe ser de solo lectura (`chatbot_ro`, T2.4): esta capa es defensa en
   profundidad.
3. Las credenciales nunca se registran ni se incluyen en mensajes de error.
4. Los datos de registros se leen **solo** a través de `UFN_FORMITEM` y `UFN_FORMITEM_DETALLE`
   con el `username` del JWT (la seguridad por registro la aplica la función).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import URL, make_url

from app.config import Settings, get_settings

ALLOWED_PREFIXES: tuple[str, ...] = ("select", "with")

_LEADING_NOISE = re.compile(r"^(?:\s+|--[^\n]*(?:\n|$)|/\*.*?\*/)+", re.DOTALL)
_TOKEN_SPLIT = re.compile(r"\s+")


class ReadOnlyError(ValueError):
    """La sentencia no es una consulta de solo lectura permitida."""


def _strip_leading_noise(sql: str) -> str:
    """Elimina espacios y comentarios iniciales para poder inspeccionar el verbo."""
    return _LEADING_NOISE.sub("", sql, count=1).lstrip()


def _first_token(sql: str) -> str:
    """Primer token de la sentencia (para mensajes de error)."""
    partes = _TOKEN_SPLIT.split(sql.strip(), maxsplit=1)
    return partes[0][:20] if partes and partes[0] else ""


def assert_read_only(sql: str) -> str:
    """Valida que `sql` sea una única consulta `SELECT`/`WITH`.

    Devuelve la sentencia original si es válida; lanza `ReadOnlyError` si no.
    """
    candidata = _strip_leading_noise(sql)
    if not candidata.lower().startswith(ALLOWED_PREFIXES):
        raise ReadOnlyError(
            "Solo se permiten consultas SELECT/WITH; "
            f"se recibió una sentencia que empieza por {_first_token(candidata)!r}."
        )

    cuerpo = candidata.rstrip().rstrip(";").rstrip()
    if ";" in cuerpo:
        raise ReadOnlyError("Solo se permite una sentencia por consulta.")

    return sql


def build_url(settings: Settings | None = None) -> URL:
    """Construye la URL de conexión aplicando el driver ODBC configurado (D18)."""
    resolved = settings or get_settings()
    url = make_url(resolved.database_chk_url.get_secret_value())
    query: dict[str, str | tuple[str, ...]] = dict(url.query)
    query["driver"] = resolved.odbc_driver
    return url.set(query=query)


_engine: Engine | None = None


def get_engine(settings: Settings | None = None) -> Engine:
    """Devuelve el engine compartido, creándolo en la primera llamada."""
    global _engine
    if _engine is None:
        resolved = settings or get_settings()
        if not resolved.database_chk_url.get_secret_value():
            raise RuntimeError("DATABASE_CHK_URL no está configurada.")
        _engine = create_engine(
            build_url(resolved),
            pool_pre_ping=True,
            pool_size=5,
            max_overflow=5,
            pool_recycle=1800,
            connect_args={"timeout": resolved.sql_timeout_seconds},
        )
    return _engine


def dispose_engine() -> None:
    """Cierra el pool (para pruebas y apagado ordenado)."""
    global _engine
    if _engine is not None:
        _engine.dispose()
        _engine = None


def run_query(
    sql: str,
    params: Mapping[str, Any] | None = None,
    *,
    engine: Engine | None = None,
) -> list[dict[str, Any]]:
    """Ejecuta una consulta parametrizada de solo lectura y devuelve filas como diccionarios."""
    assert_read_only(sql)
    destino = engine or get_engine()
    with destino.connect() as connection:
        result = connection.execute(text(sql), dict(params or {}))
        return [dict(row) for row in result.mappings()]
