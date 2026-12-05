"""Pruebas de la API de acceso con dependencias sustituidas (T2.3).

Verifican el contrato HTTP (códigos y formato de error) sin tocar la base de datos.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_settings_dep, get_user_context
from app.catalog.service import FormularioInfo
from app.config import Settings
from app.core.errors import SinAccesoAlBot
from app.main import app
from app.security.gate import UserContext

CLAVE = "clave-de-prueba-solo-para-tests"

COMPROBANTES = FormularioInfo(cod_form=1092, nombre="Registro de Comprobantes", prefijo="COM1")
CHECKLIST = FormularioInfo(cod_form=1121, nombre="Checklist de Cumplimiento", prefijo="CHV")


@pytest.fixture
def cliente() -> Iterator[TestClient]:
    """Cliente HTTP con las sustituciones de dependencias limpias al terminar."""
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _settings(**overrides: object) -> Settings:
    base: dict[str, object] = {"JWT_KEY": CLAVE}
    base.update(overrides)
    return Settings(_env_file=None, **base)  # type: ignore[arg-type]


class TestAutenticacion:
    """Sin token válido no se entra (401)."""

    def test_sin_cabecera_authorization(self, cliente: TestClient) -> None:
        app.dependency_overrides[get_settings_dep] = lambda: _settings()

        respuesta = cliente.get("/v1/me")

        assert respuesta.status_code == 401
        assert respuesta.json()["error"]["code"] == "NO_AUTENTICADO"

    def test_token_invalido(self, cliente: TestClient) -> None:
        app.dependency_overrides[get_settings_dep] = lambda: _settings()

        respuesta = cliente.get("/v1/me", headers={"Authorization": "Bearer no-es-un-token"})

        assert respuesta.status_code == 401
        assert respuesta.json()["error"]["code"] == "NO_AUTENTICADO"

    def test_esquema_incorrecto(self, cliente: TestClient) -> None:
        app.dependency_overrides[get_settings_dep] = lambda: _settings()

        respuesta = cliente.get("/v1/me", headers={"Authorization": "Basic usuario:clave"})

        assert respuesta.status_code == 401

    def test_auth_deshabilitada_en_produccion_es_rechazada(self, cliente: TestClient) -> None:
        app.dependency_overrides[get_settings_dep] = lambda: _settings(
            ENV="dev", AUTH_DISABLED=True, DEV_USERNAME="dev@dominio.pe"
        ).model_copy(update={"env": "prod"})

        respuesta = cliente.get("/v1/me")

        assert respuesta.status_code == 401


class TestAccesoDenegado:
    """Usuario autenticado sin `cUsaChatbot='1'` (403)."""

    def test_usuario_sin_flag(self, cliente: TestClient) -> None:
        def _sin_acceso() -> UserContext:
            raise SinAccesoAlBot()

        app.dependency_overrides[get_user_context] = _sin_acceso

        respuesta = cliente.get("/v1/me")

        assert respuesta.status_code == 403
        assert respuesta.json()["error"]["code"] == "SIN_ACCESO"

    def test_el_error_no_filtra_detalles_internos(self, cliente: TestClient) -> None:
        def _sin_acceso() -> UserContext:
            raise SinAccesoAlBot()

        app.dependency_overrides[get_user_context] = _sin_acceso

        cuerpo = cliente.get("/v1/me").json()

        assert set(cuerpo) == {"error"}
        assert set(cuerpo["error"]) == {"code", "message"}


class TestMe:
    """`GET /v1/me` devuelve la identidad efectiva y el alcance."""

    def test_devuelve_usuario_y_formularios(self, cliente: TestClient) -> None:
        contexto = UserContext(
            username="mleandro@hypergis.pe",
            es_aprobador=True,
            formularios=(CHECKLIST, COMPROBANTES),
            es_admin=True,
        )
        app.dependency_overrides[get_user_context] = lambda: contexto

        respuesta = cliente.get("/v1/me")

        assert respuesta.status_code == 200
        cuerpo = respuesta.json()
        assert cuerpo["username"] == "mleandro@hypergis.pe"
        assert cuerpo["es_aprobador"] is True
        # El front lo usa para mostrar u ocultar la pantalla de administración (T10.4/D82).
        assert cuerpo["es_admin"] is True
        assert [f["cod_form"] for f in cuerpo["formularios"]] == [1121, 1092]
        assert cuerpo["formularios"][1]["prefijo"] == "COM1"

    def test_health_sigue_siendo_publico(self, cliente: TestClient) -> None:
        respuesta = cliente.get("/health")

        assert respuesta.status_code == 200
        assert respuesta.json()["status"] == "ok"
