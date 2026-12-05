"""Pruebas unitarias de `app.config`."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.config import Settings, get_settings


def _settings(**overrides: object) -> Settings:
    """Construye `Settings` sin leer el `.env` del repositorio."""
    return Settings(_env_file=None, **overrides)  # type: ignore[arg-type]


class TestDefaults:
    """Valores por defecto seguros cuando no hay configuración."""

    def test_modo_dev_por_defecto(self) -> None:
        settings = _settings()
        assert settings.env == "dev"
        assert settings.is_dev is True

    def test_auth_habilitada_por_defecto(self) -> None:
        assert _settings().auth_disabled is False

    def test_limites_por_defecto(self) -> None:
        settings = _settings()
        assert settings.max_rows == 200
        assert settings.max_tool_iterations == 8
        assert settings.sql_timeout_seconds == 15

    def test_cors_por_defecto_apunta_al_front_angular(self) -> None:
        assert _settings().cors_origins_list == ["http://localhost:4200"]


class TestCargaDesdeEntorno:
    """Lectura de variables de entorno (incluidas listas separadas por coma)."""

    def test_lee_variables_simples(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("ENV", "prod")
        monkeypatch.setenv("LOG_LEVEL", "debug")
        monkeypatch.setenv("MAX_ROWS", "50")

        settings = _settings()

        assert settings.env == "prod"
        assert settings.is_dev is False
        assert settings.log_level == "DEBUG"  # se normaliza a mayúsculas
        assert settings.max_rows == 50

    def test_parsea_listas_separadas_por_coma(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("CORS_ORIGINS", "http://localhost:4200, https://app.formufacil.com")
        monkeypatch.setenv("TOOLS_ENABLED", "data, memory")

        settings = _settings()

        assert settings.cors_origins_list == [
            "http://localhost:4200",
            "https://app.formufacil.com",
        ]
        assert settings.tools_enabled == ["data", "memory"]

    def test_lista_vacia_no_produce_elementos_vacios(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("CORS_ORIGINS", "")
        assert _settings().cors_origins_list == []


class TestSecretos:
    """Los secretos no deben exponerse al serializar la configuración."""

    def test_secretos_son_secretstr(self) -> None:
        settings = _settings(
            DATABASE_CHK_URL="mssql+pyodbc://user:super-secreto@host/db",
            JWT_KEY="clave-jwt-secreta",
        )

        assert (
            settings.database_chk_url.get_secret_value()
            == "mssql+pyodbc://user:super-secreto@host/db"
        )
        assert "super-secreto" not in repr(settings)
        assert "clave-jwt-secreta" not in repr(settings)
        assert "super-secreto" not in settings.model_dump_json()


class TestGuardas:
    """Validaciones cruzadas de configuración."""

    def test_prod_con_auth_deshabilitada_falla(self) -> None:
        with pytest.raises(ValidationError, match="AUTH_DISABLED"):
            _settings(ENV="prod", AUTH_DISABLED=True)

    def test_dev_con_auth_deshabilitada_es_valido(self) -> None:
        settings = _settings(ENV="dev", AUTH_DISABLED=True)
        assert settings.auth_disabled is True


class TestCache:
    """`get_settings` se cachea para todo el proceso."""

    def test_get_settings_es_singleton(self) -> None:
        assert get_settings() is get_settings()
