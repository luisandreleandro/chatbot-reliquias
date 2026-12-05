"""Pruebas unitarias de `app.main`."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.main import app, create_app


def _rutas() -> set[str]:
    """Rutas publicadas, según el contrato OpenAPI."""
    return set(create_app().openapi()["paths"])


class TestCreateApp:
    """Construcción de la aplicación FastAPI."""

    def test_devuelve_una_app_fastapi(self) -> None:
        assert isinstance(create_app(), FastAPI)

    def test_documentacion_habilitada_en_dev(self) -> None:
        # `app` se construye con la configuración del entorno de desarrollo.
        assert create_app().docs_url == "/docs"

    def test_existe_el_endpoint_de_salud(self) -> None:
        assert "/health" in _rutas()

    def test_existen_los_endpoints_de_acceso(self) -> None:
        rutas = _rutas()

        assert "/v1/me" in rutas
        assert "/v1/formularios/{cod_form}/campos" in rutas


class TestHealth:
    """Endpoints de infraestructura."""

    def test_health_responde_ok(self) -> None:
        """Liveness: no comprueba dependencias (un fallo ajeno no debe reiniciar el proceso)."""
        with TestClient(app) as client:
            response = client.get("/health")

        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "ok"
        assert body["env"] in {"dev", "prod"}

    def test_health_es_publico(self) -> None:
        with TestClient(app) as client:
            response = client.get("/health")

        assert response.status_code == 200

    def test_devuelve_el_request_id(self) -> None:
        """Cada respuesta trae la traza del turno (para poder reportar un problema, T4.4)."""
        with TestClient(app) as client:
            respuesta = client.get("/health", headers={"X-Request-ID": "prueba-123"})

        assert respuesta.headers["X-Request-ID"] == "prueba-123"

    def test_genera_un_request_id_si_no_viene(self) -> None:
        with TestClient(app) as client:
            respuesta = client.get("/health")

        assert respuesta.headers["X-Request-ID"]

    def test_ready_pide_token(self) -> None:
        """`/ready` sí mira las dependencias, así que no puede ser anónimo."""
        with TestClient(app) as client:
            respuesta = client.get("/ready")

        assert respuesta.status_code in {401, 403}
