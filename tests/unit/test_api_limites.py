"""Límites de la API: cuota, tamaño del cuerpo y CORS (T4.5).

Las pruebas de cuota y tamaño usan `TestClient` sobre la aplicación real **sin** sustituir
dependencias: lo que se comprueba es justo que el límite actúe **antes** de la autenticación y de
cualquier consulta (por eso pedir `/v1/me` sin token da 401 las primeras veces y 429 después).
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.core.auth import ALGORITMO_DOTNET, firmar, payload_como_emite_dotnet
from app.core.limites import clave_de_cuota, registrar_limites
from app.core.ratelimit import LimiteDePeticiones
from app.main import app


@pytest.fixture
def cliente(settings: Settings) -> Iterator[TestClient]:
    """Cliente HTTP con la cuota reiniciada antes y después de cada prueba."""
    app.state.limite.reiniciar()
    limite_original = app.state.limite.limite
    maximo_original = app.state.max_body_bytes
    with TestClient(app) as test_client:
        yield test_client
    app.state.limite.reiniciar()
    app.state.limite.limite = limite_original
    app.state.max_body_bytes = maximo_original


def _token(settings: Settings, username: str) -> str:
    """Token válido para el usuario indicado (misma forma que emite la API .NET)."""
    return firmar(
        payload_como_emite_dotnet(username, settings), settings, algoritmo=ALGORITMO_DOTNET
    )


class TestCuotaPorUsuario:
    """El contador es del usuario que entra, no de la máquina."""

    def test_cuenta_las_peticiones_del_token(self, settings: Settings) -> None:
        limite = LimiteDePeticiones(limite=5)

        assert limite.consumir("u:ana@dominio.pe") is True
        assert limite.consumir("u:ana@dominio.pe") is True

        assert limite.usadas("u:ana@dominio.pe") == 2

    def test_dos_usuarios_no_comparten_cuota(self) -> None:
        limite = LimiteDePeticiones(limite=1)

        assert limite.consumir("u:ana@dominio.pe") is True
        assert limite.consumir("u:luis@dominio.pe") is True

    def test_al_agotar_devuelve_falso(self) -> None:
        limite = LimiteDePeticiones(limite=2)

        assert limite.consumir("ip:10.0.0.1") is True
        assert limite.consumir("ip:10.0.0.1") is True
        assert limite.consumir("ip:10.0.0.1") is False

    def test_la_cuota_se_renueva_al_pasar_la_ventana(self) -> None:
        limite = LimiteDePeticiones(limite=1, ventana=60.0)

        assert limite.consumir("u:ana@dominio.pe", ahora=0.0) is True
        assert limite.consumir("u:ana@dominio.pe", ahora=59.0) is False
        assert limite.consumir("u:ana@dominio.pe", ahora=61.0) is True

    def test_la_espera_baja_al_pasar_el_tiempo(self) -> None:
        limite = LimiteDePeticiones(limite=1, ventana=60.0)
        limite.consumir("u:ana@dominio.pe", ahora=0.0)

        assert limite.espera("u:ana@dominio.pe", ahora=0.0) == 60
        assert limite.espera("u:ana@dominio.pe", ahora=59.5) == 1

    def test_limite_cero_desactiva_la_cuota(self) -> None:
        limite = LimiteDePeticiones(limite=0)

        for _ in range(100):
            assert limite.consumir("u:ana@dominio.pe") is True

    def test_las_claves_viejas_se_descartan(self) -> None:
        """Sin limpieza, el diccionario crecería con cada usuario que pasa."""
        limite = LimiteDePeticiones(limite=5)

        limite.consumir("u:vieja@dominio.pe", ahora=0.0)
        limite.consumir("u:nueva@dominio.pe", ahora=10_000.0)

        assert limite.usadas("u:vieja@dominio.pe") == 0


class TestCuotaEnLaApi:
    """El middleware rechaza antes de tocar la autenticación."""

    def test_al_agotar_responde_429(self, cliente: TestClient) -> None:
        app.state.limite.limite = 2

        primera = cliente.get("/v1/me")
        segunda = cliente.get("/v1/me")
        tercera = cliente.get("/v1/me")

        assert primera.status_code == 401  # sin token: el error real
        assert segunda.status_code == 401
        assert tercera.status_code == 429
        assert tercera.json()["error"]["code"] == "LIMITE_EXCEDIDO"

    def test_indica_cuando_reintentar(self, cliente: TestClient) -> None:
        app.state.limite.limite = 1
        cliente.get("/v1/me")

        rechazada = cliente.get("/v1/me")

        assert int(rechazada.headers["Retry-After"]) >= 1

    def test_la_salud_no_consume_cuota(self, cliente: TestClient) -> None:
        """Un orquestador que comprueba la salud no puede gastar la cuota de nadie."""
        app.state.limite.limite = 1

        for _ in range(5):
            assert cliente.get("/health").status_code == 200
        assert cliente.get("/ready").status_code in {401, 403, 503}

    def test_con_token_la_cuota_es_del_usuario(
        self, cliente: TestClient, settings: Settings
    ) -> None:
        app.state.limite.limite = 5

        cliente.get("/v1/me", headers={"Authorization": f"Bearer {_token(settings, 'ana@d.pe')}"})

        assert app.state.limite.usadas("u:ana@d.pe") == 1

    def test_dos_usuarios_distintos_no_se_estorban(
        self, cliente: TestClient, settings: Settings
    ) -> None:
        app.state.limite.limite = 1
        cabeceras_ana = {"Authorization": f"Bearer {_token(settings, 'ana2@d.pe')}"}
        cabeceras_luis = {"Authorization": f"Bearer {_token(settings, 'luis2@d.pe')}"}

        cliente.get("/v1/me", headers=cabeceras_ana)

        # El segundo usuario tiene su propia cuota aunque la IP sea la misma.
        assert cliente.get("/v1/me", headers=cabeceras_luis).status_code != 429

    def test_un_token_invalido_cae_a_la_cuota_por_ip(self, cliente: TestClient) -> None:
        app.state.limite.limite = 3

        cliente.get("/v1/me", headers={"Authorization": "Bearer no-es-un-token"})

        assert app.state.limite.usadas("ip:testclient") == 1

    def test_la_ruta_de_diagnostico_se_ve_afectada(self, cliente: TestClient) -> None:
        """`/v1/*` está bajo cuota; `/docs` y la salud, no."""
        app.state.limite.limite = 1

        cliente.get("/v1/formularios/1092/campos")

        assert cliente.get("/v1/formularios/1092/campos").status_code == 429


class TestTamanoDelCuerpo:
    """413 si el cuerpo es enorme; 411 si no declara su longitud."""

    def test_un_cuerpo_demasiado_grande_se_rechaza(self, cliente: TestClient) -> None:
        app.state.max_body_bytes = 200

        respuesta = cliente.post("/v1/chat", json={"cod_form": 1092, "message": "x" * 5000})

        assert respuesta.status_code == 413
        assert respuesta.json()["error"]["code"] == "CUERPO_DEMASIADO_GRANDE"

    def test_el_rechazo_ocurre_antes_de_autenticar(self, cliente: TestClient) -> None:
        """Sin token daría 401, pero ni eso: primero se mira el tamaño."""
        app.state.max_body_bytes = 200

        respuesta = cliente.post("/v1/chat", json={"cod_form": 1092, "message": "x" * 5000})

        assert respuesta.status_code == 413

    def test_un_cuerpo_normal_pasa(self, cliente: TestClient) -> None:
        app.state.max_body_bytes = 65_536

        respuesta = cliente.post("/v1/chat", json={"cod_form": 1092, "message": "hola"})

        assert respuesta.status_code == 401  # sin token, pero no por tamaño

    def test_sin_longitud_declarada_se_pide(self) -> None:
        """Con transferencia troceada no se puede comprobar antes de leer: se pide la longitud."""
        from app.core.limites import _revisar_tamano

        peticion = Request({"type": "http", "method": "POST", "path": "/v1/chat", "headers": []})

        respuesta = _revisar_tamano(peticion, 100)

        assert respuesta is not None and respuesta.status_code == 411

    def test_una_longitud_ilegible_se_pide(self) -> None:
        from app.core.limites import _revisar_tamano

        peticion = Request(
            {
                "type": "http",
                "method": "POST",
                "path": "/v1/chat",
                "headers": [(b"content-length", b"miles")],
            }
        )

        respuesta = _revisar_tamano(peticion, 100)

        assert respuesta is not None and respuesta.status_code == 411

    def test_los_get_no_llevan_cuerpo(self, cliente: TestClient) -> None:
        """Un `GET` sin `Content-Length` es lo normal: no se le pide nada."""
        assert cliente.get("/v1/me").status_code == 401


class TestCors:
    """Solo el cliente Angular configurado puede llamar desde el navegador."""

    def test_el_origen_permitido_recibe_cabeceras(self, cliente: TestClient) -> None:
        respuesta = cliente.options(
            "/v1/chat",
            headers={
                "Origin": "http://localhost:4200",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization",
            },
        )

        assert respuesta.headers["access-control-allow-origin"] == "http://localhost:4200"
        assert "authorization" in respuesta.headers["access-control-allow-headers"].lower()

    def test_un_origen_desconocido_no_recibe_cabeceras(self, cliente: TestClient) -> None:
        respuesta = cliente.options(
            "/v1/chat",
            headers={
                "Origin": "http://sitio-malicioso.example",
                "Access-Control-Request-Method": "POST",
            },
        )

        assert "access-control-allow-origin" not in respuesta.headers

    def test_la_traza_se_expone_para_que_el_cliente_la_lea(self, cliente: TestClient) -> None:
        respuesta = cliente.get("/health", headers={"Origin": "http://localhost:4200"})

        assert "X-Request-ID" in respuesta.headers["access-control-expose-headers"]


class TestClaveDeCuota:
    """Cómo se elige la clave (lo que decide de quién es la cuota)."""

    def test_usa_el_usuario_del_token(self, settings: Settings) -> None:
        peticion = Request(
            {
                "type": "http",
                "method": "GET",
                "path": "/v1/me",
                "headers": [(b"authorization", f"Bearer {_token(settings, 'ana3@d.pe')}".encode())],
                "client": ("10.0.0.9", 1234),
            }
        )

        assert clave_de_cuota(peticion, settings) == "u:ana3@d.pe"

    def test_sin_token_usa_la_ip(self, settings: Settings) -> None:
        peticion = Request(
            {
                "type": "http",
                "method": "GET",
                "path": "/v1/me",
                "headers": [],
                "client": ("10.0.0.9", 1234),
            }
        )

        assert clave_de_cuota(peticion, settings) == "ip:10.0.0.9"


def test_el_registro_de_limites_es_idempotente(settings: Settings) -> None:
    """Registrar los límites deja la configuración en `app.state` (para pruebas y diagnóstico)."""
    from fastapi import FastAPI

    aplicacion = FastAPI()
    otra = get_settings().model_copy(update={"rate_limit_per_minute": 7})

    registrar_limites(aplicacion, otra)

    assert aplicacion.state.limite.limite == 7
