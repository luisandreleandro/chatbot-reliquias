"""Pruebas unitarias de `scripts.make_token` (T2.3).

El script es la herramienta con la que se comprueba si un token **real** de la API .NET es
aceptado (`--verificar`) y la que genera tokens de prueba **intercambiables** con los reales.
Si esto se rompe, no hay forma de diagnosticar un 401 en producción.
"""

from __future__ import annotations

import base64
import json

import pytest

from app.config import Settings
from app.core.auth import ALGORITMO_DOTNET, ALGORITMO_ESTANDAR, decode_token
from scripts import make_token

CLAVE = "clave-solo-para-tests-de-make-token"
ISSUER = "https://formufacil.com"
AUDIENCE = "FormufacilCollector"
USUARIO = "mochoa@agmr.ca"


@pytest.fixture
def settings() -> Settings:
    return Settings(  # type: ignore[arg-type]
        _env_file=None,  # type: ignore[call-arg]
        JWT_KEY=CLAVE,
        JWT_ISSUER=ISSUER,
        JWT_AUDIENCE=AUDIENCE,
        DEV_USERNAME=USUARIO,
    )


@pytest.fixture(autouse=True)
def _config_de_prueba(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """Aísla el script del `.env` real (que contiene la clave de producción)."""
    monkeypatch.setattr(make_token, "get_settings", lambda: settings)


def _cabecera(token: str) -> dict[str, object]:
    crudo = base64.urlsafe_b64decode(token.split(".")[0] + "==")
    return json.loads(crudo)


class TestCrearToken:
    """El token generado debe ser intercambiable con el que emite .NET."""

    def test_lo_acepta_el_propio_validador(self, settings: Settings) -> None:
        claims = decode_token(make_token.crear_token(USUARIO), settings)

        assert claims.username == USUARIO

    def test_usa_el_algoritmo_de_dotnet(self) -> None:
        assert _cabecera(make_token.crear_token(USUARIO))["alg"] == ALGORITMO_DOTNET

    def test_admite_el_algoritmo_estandar(self, settings: Settings) -> None:
        token = make_token.crear_token(USUARIO, algoritmo=ALGORITMO_ESTANDAR)

        assert _cabecera(token)["alg"] == ALGORITMO_ESTANDAR
        assert decode_token(token, settings).username == USUARIO

    def test_propaga_los_datos_del_usuario(self, settings: Settings) -> None:
        token = make_token.crear_token(USUARIO, nombre="Maria Choca", empresa=7, es_aprobador=True)
        claims = decode_token(token, settings)

        assert (claims.nombre, claims.empresa, claims.es_aprobador) == ("Maria Choca", 7, True)


class TestMain:
    """Salida de la CLI: imprime el token, nunca la clave."""

    def test_genera_e_imprime_el_token(
        self, settings: Settings, capsys: pytest.CaptureFixture[str]
    ) -> None:
        codigo = make_token.main(["--username", USUARIO, "--minutos", "5"])
        salida = capsys.readouterr().out

        assert codigo == 0
        token = salida.strip().splitlines()[-1]
        assert decode_token(token, settings).username == USUARIO

    def test_nunca_imprime_la_clave(self, capsys: pytest.CaptureFixture[str]) -> None:
        make_token.main(["--username", USUARIO])
        salida = capsys.readouterr().out

        assert CLAVE not in salida

    def test_usa_el_dev_username_cuando_no_se_indica(
        self, settings: Settings, capsys: pytest.CaptureFixture[str]
    ) -> None:
        codigo = make_token.main([])
        salida = capsys.readouterr().out

        assert codigo == 0
        assert decode_token(salida.strip().splitlines()[-1], settings).username == USUARIO

    def test_sin_usuario_ni_dev_username_falla(
        self, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            make_token,
            "get_settings",
            lambda: Settings(  # type: ignore[arg-type]
                _env_file=None,  # type: ignore[call-arg]
                JWT_KEY=CLAVE,
                JWT_ISSUER=ISSUER,
                JWT_AUDIENCE=AUDIENCE,
                DEV_USERNAME="",
            ),
        )

        assert make_token.main([]) == 1
        assert "DEV_USERNAME" in capsys.readouterr().out

    def test_curl_incluye_el_token(self, capsys: pytest.CaptureFixture[str]) -> None:
        make_token.main(["--username", USUARIO, "--curl", "--url", "http://localhost:9000"])
        salida = capsys.readouterr().out

        assert "http://localhost:9000/v1/me" in salida
        assert "Authorization: Bearer" in salida


class TestVerificar:
    """Diagnóstico de un token ajeno: es lo que se usó con el token real de .NET."""

    def test_token_valido_devuelve_cero(self, capsys: pytest.CaptureFixture[str]) -> None:
        token = make_token.crear_token(USUARIO, nombre="Maria Choca", es_aprobador=True)
        capsys.readouterr()

        assert make_token.verificar(token) == 0
        salida = capsys.readouterr().out
        assert "[VÁLIDO]" in salida
        assert USUARIO in salida
        assert "es_aprobador  = True" in salida

    def test_token_de_outra_clave_se_rechaza(
        self, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        ajeno = make_token.crear_token(USUARIO)  # firmado con la clave de prueba
        monkeypatch.setattr(
            make_token,
            "get_settings",
            lambda: Settings(  # type: ignore[arg-type]
                _env_file=None,  # type: ignore[call-arg]
                JWT_KEY="otra-clave-distinta",
                JWT_ISSUER=ISSUER,
                JWT_AUDIENCE=AUDIENCE,
            ),
        )

        assert make_token.verificar(ajeno) == 1
        assert "[RECHAZADO]" in capsys.readouterr().out

    def test_basura_se_rechaza(self, capsys: pytest.CaptureFixture[str]) -> None:
        assert make_token.verificar("no-soy-un-token") == 1
        assert "[RECHAZADO]" in capsys.readouterr().out

    def test_no_imprime_la_clave_al_rechazar(
        self, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            make_token,
            "get_settings",
            lambda: Settings(  # type: ignore[arg-type]
                _env_file=None,  # type: ignore[call-arg]
                JWT_KEY="otra-clave-distinta",
                JWT_ISSUER=ISSUER,
                JWT_AUDIENCE=AUDIENCE,
            ),
        )

        make_token.verificar(make_token.crear_token(USUARIO))

        assert "otra-clave-distinta" not in capsys.readouterr().out

    def test_verificar_no_genera_otro_token(self, capsys: pytest.CaptureFixture[str]) -> None:
        """Con `--verificar` no debe entrar en la rama de generación."""
        token = make_token.crear_token(USUARIO)

        assert make_token.main(["--verificar", token, "--username", "otro@dominio.pe"]) == 0
        assert "Token:" not in capsys.readouterr().out
