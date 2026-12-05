"""Pruebas unitarias de `app.db.mssql` (sin conexión a SQL Server)."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine

from app.config import Settings
from app.db.mssql import ReadOnlyError, assert_read_only, build_url, run_query

DSN = (
    "mssql+pyodbc://usuario:clave@host:1433/BDCHK_FORMUFACIL"
    "?driver=ODBC+Driver+18+for+SQL+Server&encrypt=yes&TrustServerCertificate=yes"
)


def _settings(**overrides: object) -> Settings:
    return Settings(_env_file=None, **overrides)  # type: ignore[arg-type]


class TestAssertReadOnly:
    """La capa de datos solo admite consultas de lectura."""

    @pytest.mark.parametrize(
        "sql",
        [
            "SELECT 1",
            "select * from dbo.UFN_FORMITEM(1121, 'x')",
            "   \n\t SELECT COUNT(*) FROM dbo.FORMITEM",
            "-- comentario\nSELECT 1",
            "/* bloque */ SELECT 1",
            "WITH x AS (SELECT 1 AS n) SELECT n FROM x",
            "SELECT 1;",
        ],
    )
    def test_acepta_consultas_de_lectura(self, sql: str) -> None:
        assert assert_read_only(sql) == sql

    @pytest.mark.parametrize(
        "sql",
        [
            "UPDATE dbo.FORMITEM SET cCodEstado = 'X'",
            "DELETE FROM dbo.FORMITEM",
            "INSERT INTO dbo.FORMITEM VALUES (1)",
            "DROP TABLE dbo.FORMITEM",
            "TRUNCATE TABLE dbo.FORMITEM",
            "EXEC dbo.sp_who",
            "MERGE dbo.FORMITEM AS t USING x ON 1=1",
            "GRANT SELECT ON dbo.FORMITEM TO public",
            "-- comentario\nDELETE FROM dbo.FORMITEM",
            "",
            "   ",
        ],
    )
    def test_rechaza_sentencias_de_escritura(self, sql: str) -> None:
        with pytest.raises(ReadOnlyError):
            assert_read_only(sql)

    @pytest.mark.parametrize(
        "sql",
        [
            "SELECT 1; DROP TABLE dbo.FORMITEM",
            "SELECT 1; SELECT 2",
        ],
    )
    def test_rechaza_multiples_sentencias(self, sql: str) -> None:
        with pytest.raises(ReadOnlyError, match="una sentencia"):
            assert_read_only(sql)

    def test_el_mensaje_de_error_no_incluye_la_consulta_completa(self) -> None:
        with pytest.raises(ReadOnlyError) as excinfo:
            assert_read_only("UPDATE dbo.FORMITEM SET secreto = 'valor'")

        assert "valor" not in str(excinfo.value)


class TestBuildUrl:
    """La URL respeta el driver configurado y conserva el resto de parámetros."""

    def test_aplica_el_driver_por_defecto(self) -> None:
        url = build_url(_settings(DATABASE_CHK_URL=DSN))

        assert url.drivername == "mssql+pyodbc"
        assert url.query["driver"] == "ODBC Driver 18 for SQL Server"
        assert url.query["encrypt"] == "yes"
        assert url.query["TrustServerCertificate"] == "yes"
        assert url.host == "host"
        assert url.database == "BDCHK_FORMUFACIL"

    def test_permite_sobrescribir_el_driver(self) -> None:
        url = build_url(_settings(DATABASE_CHK_URL=DSN, ODBC_DRIVER="FreeTDS"))

        assert url.query["driver"] == "FreeTDS"

    def test_no_expone_la_contrasena_en_el_repr(self) -> None:
        url = build_url(_settings(DATABASE_CHK_URL=DSN))

        assert "clave" not in repr(url)


class TestRunQuery:
    """`run_query` valida antes de ejecutar y devuelve filas como diccionarios."""

    def test_devuelve_filas_como_diccionarios(self) -> None:
        engine = create_engine("sqlite://")
        try:
            filas = run_query("SELECT 1 AS n, 'x' AS t", engine=engine)
        finally:
            engine.dispose()

        assert filas == [{"n": 1, "t": "x"}]

    def test_acepta_parametros_enlazados(self) -> None:
        engine = create_engine("sqlite://")
        try:
            filas = run_query("SELECT :valor AS v", {"valor": "20513338881"}, engine=engine)
        finally:
            engine.dispose()

        assert filas == [{"v": "20513338881"}]

    def test_rechaza_escritura_antes_de_conectar(self) -> None:
        # Si intentara conectar, `create_engine("sqlite://")` fallaría por sentencia inválida.
        engine = create_engine("sqlite://")
        try:
            with pytest.raises(ReadOnlyError):
                run_query("UPDATE t SET x = 1", engine=engine)
        finally:
            engine.dispose()
