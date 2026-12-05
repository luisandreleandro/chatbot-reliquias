"""Redacción de secretos en los logs (T4.4).

El caso que se prueba aquí es el que no se puede permitir: que un secreto acabe escrito en un log.
La redacción se aplica en **un único processor** de structlog por el que pasan todos los eventos,
así que se prueba por dos vías: la función pura y un evento real capturado de la salida.
"""

from __future__ import annotations

import json

import pytest
import structlog
from pydantic import SecretStr

from app.config import Settings
from app.core import logging as logging_app


@pytest.fixture
def settings() -> Settings:
    return Settings(  # type: ignore[arg-type]
        _env_file=None,  # type: ignore[call-arg]
        JWT_KEY="clave-de-prueba",
        ENV="prod",
        LOG_LEVEL="INFO",
    )


class TestClavesSensibles:
    """Qué se considera secreto."""

    @pytest.mark.parametrize(
        "clave",
        [
            "jwt_key",
            "JWT_KEY",
            "pg_dsn",
            "database_chk_url",
            "azure_openai_api_key",
            "openai_api_key",
            "qdrant_api_key",
            "postgres_password",
            "authorization",
            "api-key",
            "password",
            "refresh_token",
            "Secreto",
        ],
    )
    def test_se_reconocen_los_secretos(self, clave: str) -> None:
        assert logging_app.es_clave_sensible(clave) is True

    @pytest.mark.parametrize("clave", ["tool", "username", "parametros", "cod_form", "ms"])
    def test_los_campos_normales_no_se_tocan(self, clave: str) -> None:
        assert logging_app.es_clave_sensible(clave) is False


class TestRedactar:
    """El valor tapado no depende de la forma del evento."""

    def test_tapa_el_valor_de_una_clave_sensible(self) -> None:
        assert logging_app.redactar("postgres://…", clave="pg_dsn") == logging_app.TAPADO

    def test_deja_los_valores_normales(self) -> None:
        assert logging_app.redactar("contar_registros", clave="tool") == "contar_registros"

    def test_tapa_dentro_de_un_diccionario(self) -> None:
        """Los parámetros de una tool llegan anidados: la redacción tiene que bajar."""
        documento = {
            "tool": "recordar",
            "parametros": {"texto": "algo", "api_key": "sk-real"},
            "cabeceras": {"Authorization": "Bearer abc"},
        }

        limpio = logging_app.redactar(documento)

        assert limpio["parametros"]["api_key"] == logging_app.TAPADO
        assert limpio["cabeceras"]["Authorization"] == logging_app.TAPADO
        assert limpio["parametros"]["texto"] == "algo"

    def test_tapa_dentro_de_una_lista(self) -> None:
        limpio = logging_app.redactar([{"password": "x"}, {"tool": "y"}])

        assert limpio[0]["password"] == logging_app.TAPADO
        assert limpio[1]["tool"] == "y"

    def test_reconoce_los_secretstr(self) -> None:
        """`SecretStr` evita imprimir por accidente, pero aquí se convierte a texto: se tapa."""
        assert logging_app.redactar(SecretStr("clave-real")) == logging_app.TAPADO

    def test_tapa_las_credenciales_de_una_url(self) -> None:
        """Un driver puede devolver la DSN dentro de un mensaje de error."""
        mensaje = "connection failed: postgresql+asyncpg://chatbot:s3creto@postgres:5432/chatbot"

        limpio = logging_app.redactar(mensaje)

        assert "s3creto" not in limpio
        assert "postgresql+asyncpg://" in limpio

    def test_no_toca_los_numeros_ni_los_booleanos(self) -> None:
        assert logging_app.redactar(36, clave="filas") == 36
        assert logging_app.redactar(True, clave="ok") is True


class TestSalidaDeLosLogs:
    """El processor de verdad, sobre un evento emitido."""

    def test_un_evento_con_secreto_no_lo_escribe(self, settings: Settings, capsys: object) -> None:
        logging_app.configurar_logging(settings)
        registro = structlog.get_logger("prueba")

        registro.info("llamada", tool="buscar_campo", pg_dsn="postgres://u:clave-real@host/db")

        salida = capsys.readouterr().out  # type: ignore[attr-defined]
        assert "clave-real" not in salida
        assert logging_app.TAPADO in salida

    def test_en_produccion_cada_evento_es_una_linea_json(
        self, settings: Settings, capsys: object
    ) -> None:
        logging_app.configurar_logging(settings)
        registro = structlog.get_logger("prueba")

        registro.info("turno_respondido", username="u@d.pe", filas=36)

        linea = capsys.readouterr().out.strip().splitlines()[-1]  # type: ignore[attr-defined]
        evento = json.loads(linea)
        assert evento["event"] == "turno_respondido"
        assert evento["username"] == "u@d.pe"
        assert evento["filas"] == 36

    def test_el_nivel_filtra_lo_que_no_interesa(self, settings: Settings, capsys: object) -> None:
        """En `INFO` no se escribe un `debug` (el ruido tapa los incidentes)."""
        logging_app.configurar_logging(settings)
        registro = structlog.get_logger("prueba")

        registro.debug("detalle_interno", valor="x")

        assert "detalle_interno" not in capsys.readouterr().out  # type: ignore[attr-defined]


class TestDetalleDelError:
    """Un fallo se registra con su mensaje, acotado (T9.10).

    Medido el 2026-09-30: un turno que cae registrando solo el **nombre** de la excepción
    (`ImportError`) no se puede diagnosticar —costó una hora de búsqueda— y deja al usuario con un
    error que nadie sabe explicar.
    """

    def test_recorta_el_mensaje_largo(self) -> None:
        detalle = logging_app.detalle_del_error(ValueError("x" * 500))

        assert len(detalle) == logging_app.LARGO_MAXIMO_ERROR

    def test_normaliza_los_saltos_de_linea(self) -> None:
        detalle = logging_app.detalle_del_error(ValueError("linea1\nlinea2\ttabulado"))

        assert detalle == "linea1 linea2 tabulado"

    def test_una_excepcion_sin_mensaje_usa_su_tipo(self) -> None:
        assert logging_app.detalle_del_error(ImportError()) == "ImportError"

    def test_el_mensaje_de_un_import_error_se_conserva(self) -> None:
        """El caso real: saber QUE import fallo, no solo que hubo un ImportError."""
        exc = ImportError("cannot import name campos_con_el_valor from app.db.detalle_repo")

        assert "campos_con_el_valor" in logging_app.detalle_del_error(exc)

    def test_un_secreto_en_el_mensaje_se_tapa_al_registrarlo(
        self, settings: Settings, capsys: object
    ) -> None:
        """El detalle pasa por la redacción como cualquier otro valor."""
        logging_app.configurar_logging(settings)
        structlog.get_logger("prueba").warning(
            "turno_sse_fallido",
            detalle=logging_app.detalle_del_error(RuntimeError("dsn=postgresql://u:clave@host/db")),
        )

        salida = capsys.readouterr().out  # type: ignore[attr-defined]
        assert "clave" not in salida
        assert "***" in salida
