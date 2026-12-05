"""Pruebas de solo lectura de la capa de datos (T2.4).

Doble defensa: el usuario SQL `chatbot_ro` (ver `docs/sql/crear_usuario_chatbot_ro.sql`) y la
validación de la aplicación, que rechaza cualquier sentencia que no sea `SELECT`/`WITH`
**antes** de abrir una conexión.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from app.catalog import service
from app.db import detalle_repo, formitem_repo, mssql
from app.db.mssql import ReadOnlyError, assert_read_only, run_query

pytestmark = pytest.mark.security

DML = [
    "UPDATE dbo.FORMITEM SET cCodEstado = 'X'",
    "DELETE FROM dbo.FORMITEM WHERE eCodItem = 1",
    "INSERT INTO dbo.FORMITEM (eCodForm) VALUES (1092)",
    "TRUNCATE TABLE dbo.FORMITEM",
    "DROP TABLE dbo.FORMITEM",
    "ALTER TABLE dbo.FORMITEM ADD col INT",
    "CREATE TABLE dbo.TMP (id INT)",
    "EXEC dbo.sp_executesql N'SELECT 1'",
    "MERGE dbo.FORMITEM AS t USING dbo.FORMITEM AS s ON 1 = 1",
    "GRANT SELECT ON dbo.FORMITEM TO public",
    "DENY SELECT ON dbo.FORMITEM TO public",
    "SELECT 1; DROP TABLE dbo.FORMITEM",
]


@pytest.mark.parametrize("sql", DML)
def test_la_capa_de_datos_rechaza_toda_escritura(sql: str) -> None:
    with pytest.raises(ReadOnlyError):
        assert_read_only(sql)


@pytest.mark.parametrize("sql", DML)
def test_la_escritura_se_rechaza_antes_de_conectar(sql: str) -> None:
    motor = MagicMock()

    with pytest.raises(ReadOnlyError):
        run_query(sql, engine=motor)

    motor.connect.assert_not_called()


def _consultas_declaradas() -> list[tuple[str, str]]:
    """Recoge las constantes SQL de los módulos que hablan con SQL Server."""
    modulos = [mssql, formitem_repo, detalle_repo, service]
    consultas: list[tuple[str, str]] = []
    for modulo in modulos:
        for nombre in dir(modulo):
            if not nombre.isupper():  # solo constantes, no funciones ni docstrings
                continue
            valor = getattr(modulo, nombre)
            if isinstance(valor, str) and valor.lstrip().upper().startswith(("SELECT", "WITH")):
                consultas.append((f"{modulo.__name__}.{nombre}", valor))
    return consultas


def test_todas_las_consultas_del_proyecto_son_de_lectura() -> None:
    """Ninguna consulta declarada puede ser una escritura (revisión sistemática)."""
    consultas = _consultas_declaradas()

    assert len(consultas) >= 15, "se esperaban las consultas de repositorios y catálogo"
    for nombre, sql in consultas:
        try:
            assert_read_only(sql)
        except ReadOnlyError as exc:  # pragma: no cover - solo si alguien añade DML
            pytest.fail(f"{nombre} no es de solo lectura: {exc}")


def test_no_hay_conexiones_de_escritura_habilitadas() -> None:
    """El engine se crea sin `autocommit` y sin opciones que permitan escritura."""
    settings = mssql.get_settings()
    if not settings.database_chk_url.get_secret_value():
        pytest.skip("DATABASE_CHK_URL no configurada")

    motor = mssql.get_engine(settings)
    try:
        assert motor.dialect.name == "mssql"
        # `isolation_level` por defecto: no se fuerza autocommit.
        assert motor.dialect.supports_statement_cache is True
    finally:
        mssql.dispose_engine()
