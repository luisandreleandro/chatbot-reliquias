"""`GET`/`DELETE /v1/memory` con la memoria sustituida (T4.2c).

Verifican el contrato HTTP (códigos, formato y aislamiento por `username` tomado del JWT) sin
tocar PostgreSQL; la persistencia real se prueba en `tests/integration/test_memory_long_term.py`.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator, Sequence
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_memoria, get_user_context
from app.catalog.service import FormularioInfo
from app.main import app
from app.memory.long_term import EntradaDeMemoria
from app.security.gate import UserContext

USUARIO = "usuario@dominio.pe"
COMPROBANTES = FormularioInfo(cod_form=1092, nombre="Registro de Comprobantes", prefijo="COM1")


class MemoriaFalsa:
    """Memoria de largo plazo en memoria del proceso."""

    def __init__(self) -> None:
        self.entradas: list[EntradaDeMemoria] = []
        self.borrados: list[uuid.UUID] | None = "sin-llamar"  # type: ignore[assignment]
        self.vista: str | None = None

    async def listar(
        self, *, tipos: Sequence[str] | None = None, limite: int = 50
    ) -> list[EntradaDeMemoria]:
        self.vista = str(tipos)
        filtradas = [e for e in self.entradas if e.tipo in tipos] if tipos else list(self.entradas)
        return filtradas[:limite]

    async def olvidar(self, *, ids: Sequence[uuid.UUID] | None = None) -> int:
        self.borrados = list(ids) if ids is not None else None
        if ids is None:
            borradas = len(self.entradas)
            self.entradas = []
            return borradas
        buscados = set(ids)
        antes = len(self.entradas)
        self.entradas = [e for e in self.entradas if e.id not in buscados]
        return antes - len(self.entradas)


@pytest.fixture
def memoria() -> MemoriaFalsa:
    return MemoriaFalsa()


@pytest.fixture
def cliente(memoria: MemoriaFalsa) -> Iterator[TestClient]:
    contexto = UserContext(username=USUARIO, es_aprobador=False, formularios=(COMPROBANTES,))
    app.dependency_overrides[get_user_context] = lambda: contexto
    app.dependency_overrides[get_memoria] = lambda: memoria
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _entrada(texto: str, *, tipo: str = "hecho") -> EntradaDeMemoria:
    return EntradaDeMemoria(id=uuid.uuid4(), tipo=tipo, texto=texto, importancia=1, origen="tool")


class TestListar:
    """`GET /v1/memory`."""

    def test_devuelve_la_memoria_del_usuario(
        self, cliente: TestClient, memoria: MemoriaFalsa
    ) -> None:
        memoria.entradas = [_entrada("Prefiere las fechas de registro", tipo="preferencia")]

        respuesta = cliente.get("/v1/memory")

        assert respuesta.status_code == 200
        cuerpo = respuesta.json()
        assert cuerpo["username"] == USUARIO
        assert cuerpo["total"] == 1
        assert cuerpo["entradas"][0]["texto"] == "Prefiere las fechas de registro"
        assert cuerpo["entradas"][0]["tipo"] == "preferencia"

    def test_sin_memoria_devuelve_lista_vacia(self, cliente: TestClient) -> None:
        respuesta = cliente.get("/v1/memory")

        assert respuesta.status_code == 200
        assert respuesta.json() == {"username": USUARIO, "total": 0, "entradas": []}

    def test_filtra_por_tipo(self, cliente: TestClient, memoria: MemoriaFalsa) -> None:
        memoria.entradas = [_entrada("a", tipo="hecho"), _entrada("b", tipo="alias")]

        respuesta = cliente.get("/v1/memory", params={"tipos": "alias"})

        assert [e["texto"] for e in respuesta.json()["entradas"]] == ["b"]

    def test_limite_fuera_de_rango_es_rechazado(self, cliente: TestClient) -> None:
        assert cliente.get("/v1/memory", params={"limite": 0}).status_code == 422

    def test_no_expone_campos_internos(self, cliente: TestClient, memoria: MemoriaFalsa) -> None:
        memoria.entradas = [_entrada("algo")]

        cuerpo: dict[str, Any] = cliente.get("/v1/memory").json()

        assert set(cuerpo["entradas"][0]) == {"id", "tipo", "texto", "importancia", "origen"}

    def test_sin_token_no_se_entra(self, cliente: TestClient) -> None:
        """El `username` sale del contexto autenticado, nunca del cuerpo de la petición."""
        app.dependency_overrides.pop(get_user_context, None)

        respuesta = cliente.get("/v1/memory")

        assert respuesta.status_code == 401


class TestBorrar:
    """`DELETE /v1/memory` (US-10: «olvídalo»)."""

    def test_borra_todo(self, cliente: TestClient, memoria: MemoriaFalsa) -> None:
        memoria.entradas = [_entrada("a"), _entrada("b")]

        respuesta = cliente.delete("/v1/memory")

        assert respuesta.status_code == 200
        assert respuesta.json() == {"username": USUARIO, "borradas": 2}
        assert memoria.borrados is None  # sin ids: todo lo del usuario

    def test_borra_solo_los_identificadores_indicados(
        self, cliente: TestClient, memoria: MemoriaFalsa
    ) -> None:
        primera, segunda = _entrada("a"), _entrada("b")
        memoria.entradas = [primera, segunda]

        respuesta = cliente.delete("/v1/memory", params={"ids": str(primera.id)})

        assert respuesta.json()["borradas"] == 1
        assert memoria.borrados == [primera.id]
        assert [e.id for e in memoria.entradas] == [segunda.id]

    def test_un_identificador_mal_formado_es_rechazado(self, cliente: TestClient) -> None:
        assert cliente.delete("/v1/memory", params={"ids": "no-es-uuid"}).status_code == 422

    def test_borra_una_entrada_por_ruta(self, cliente: TestClient, memoria: MemoriaFalsa) -> None:
        """`DELETE /v1/memory/{id}` (02_DISENO §6)."""
        entrada = _entrada("a")
        memoria.entradas = [entrada, _entrada("b")]

        respuesta = cliente.delete(f"/v1/memory/{entrada.id}")

        assert respuesta.status_code == 200
        assert respuesta.json()["borradas"] == 1
        assert [e.texto for e in memoria.entradas] == ["b"]

    def test_una_entrada_que_no_es_del_usuario_da_404(
        self, cliente: TestClient, memoria: MemoriaFalsa
    ) -> None:
        """No se distingue «no existe» de «no es tuya»."""
        respuesta = cliente.delete(f"/v1/memory/{uuid.uuid4()}")

        assert respuesta.status_code == 404
        assert respuesta.json()["error"]["code"] == "NO_ENCONTRADO"

    def test_sin_token_no_se_borra_nada(self, cliente: TestClient, memoria: MemoriaFalsa) -> None:
        memoria.entradas = [_entrada("a")]
        app.dependency_overrides.pop(get_user_context, None)

        respuesta = cliente.delete("/v1/memory")

        assert respuesta.status_code == 401
        assert len(memoria.entradas) == 1
