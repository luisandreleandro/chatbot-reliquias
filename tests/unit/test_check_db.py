"""Pruebas unitarias de `scripts.check_db` (sin acceso a la base de datos)."""

from __future__ import annotations

from sqlalchemy import Engine

from scripts.check_db import (
    DEFAULT_CAMPO,
    DEFAULT_COD_FORM,
    DEFAULT_COD_FORM_CABECERA,
    DEFAULT_CORRELATIVO,
    build_engine,
    parse_args,
)


class TestArgumentos:
    """Valores por defecto y sobrescritura de argumentos."""

    def test_valores_por_defecto(self) -> None:
        args = parse_args([])
        assert args.cod_form == DEFAULT_COD_FORM
        assert args.cod_form_cabecera == DEFAULT_COD_FORM_CABECERA
        assert args.correlativo == DEFAULT_CORRELATIVO
        assert args.campo == DEFAULT_CAMPO
        assert args.username is None

    def test_sobrescribe_formulario_y_correlativo(self) -> None:
        args = parse_args(["--cod-form", "1092", "--correlativo", "COM1000000011"])
        assert args.cod_form == 1092
        assert args.correlativo == "COM1000000011"


class TestEngine:
    """El engine se construye sin abrir conexión (no requiere red)."""

    def test_build_engine_es_lazy(self) -> None:
        engine = build_engine(
            "mssql+pyodbc://user:pass@localhost:1433/DB"
            "?driver=ODBC+Driver+18+for+SQL+Server&TrustServerCertificate=yes",
            timeout_seconds=15,
        )
        try:
            assert isinstance(engine, Engine)
        finally:
            engine.dispose()
