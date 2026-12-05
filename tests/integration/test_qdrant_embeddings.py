"""Qdrant y embeddings reales (T4.2b).

Dos comprobaciones contra los servicios de verdad:

- **Qdrant del compose**: guardar y recuperar memoria con vectores de prueba (sin gastar tokens de
  embeddings) y verificar el **aislamiento por usuario**. Los puntos de prueba se borran al final.
- **Embeddings de OpenAI**: una llamada mínima para confirmar que el modelo configurado responde y
  que la dimensión del vector coincide con la de la colección.

Se saltan si Qdrant no escucha, si `VECTOR_ENABLED` está apagado o si no hay `OPENAI_API_KEY`.
"""

from __future__ import annotations

import socket
import uuid
from collections.abc import AsyncIterator
from urllib.parse import urlsplit

import pytest
from qdrant_client import AsyncQdrantClient

from app.config import Settings
from app.core.errors import ErrorDependencia
from app.llm.embeddings import ClienteDeEmbeddings
from app.vector import qdrant as memoria

pytestmark = [pytest.mark.integration]

ANA = "smoke-ana@dominio.pe"
LUIS = "smoke-luis@dominio.pe"


def _dimension(settings: Settings) -> int:
    """Dimensión de los vectores de prueba: **la de la configuración**, no una inventada.

    Usar una dimensión propia (8) fue un error real: la primera ejecución creó la colección del
    compose con 8 dimensiones y, como `asegurar_coleccion` no lo comprobaba, todas las
    indexaciones y búsquedas reales fallaban con 400 y la memoria caía a `pg_trgm` en silencio.
    """
    return int(settings.embeddings_vector_size)


def _puerto(url: str) -> tuple[str, int]:
    partes = urlsplit(url)
    return partes.hostname or "localhost", partes.port or 6333


def _qdrant_escucha(settings: Settings) -> bool:
    host, puerto = _puerto(settings.qdrant_url)
    try:
        with socket.create_connection((host, puerto), timeout=2):
            return True
    except OSError:
        return False


@pytest.fixture
async def cliente(settings: Settings) -> AsyncIterator[AsyncQdrantClient]:
    if not settings.vector_enabled:
        pytest.skip("VECTOR_ENABLED está apagado")
    if not _qdrant_escucha(settings):
        pytest.skip("Qdrant no está levantado (docker compose up -d qdrant)")
    api = memoria.get_cliente(settings)
    await memoria.asegurar_coleccion(api, dimension=_dimension(settings))
    yield api
    # Limpieza: fuera los puntos de prueba (la colección es la real).
    await memoria.borrar(ANA, cliente=api)
    await memoria.borrar(LUIS, cliente=api)
    await memoria.cerrar_cliente()


def _punto(username: str, texto: str, vector: list[float]) -> memoria.PuntoDeMemoria:
    return memoria.PuntoDeMemoria(
        vector=vector, username=username, texto=texto, tipo="hecho", pg_id=uuid.uuid4()
    )


class TestQdrantReal:
    """El servidor del compose se comporta como el de memoria en lo que nos importa."""

    async def test_la_coleccion_existe_con_la_dimension_esperada(
        self, settings: Settings, cliente: AsyncQdrantClient
    ) -> None:
        informacion = await cliente.get_collection(memoria.COLECCION_MEMORIA)

        assert informacion.config.params.vectors.size == settings.embeddings_vector_size

    async def test_una_dimension_distinta_falla_claro(self, settings: Settings) -> None:
        """Si la colección no cuadra con la configuración, hay que enterarse **ya** (no degradar).

        Se comprueba contra una colección real de Qdrant con otra dimensión.
        """
        if not _qdrant_escucha(settings):
            pytest.skip("Qdrant no está levantado (docker compose up -d qdrant)")
        api = memoria.get_cliente(settings)
        try:
            with pytest.raises(ErrorDependencia):
                await memoria.asegurar_coleccion(
                    api, dimension=int(settings.embeddings_vector_size) + 1
                )
        finally:
            await memoria.cerrar_cliente()

    async def test_guardar_y_recuperar(
        self, settings: Settings, cliente: AsyncQdrantClient
    ) -> None:
        """Con vectores de prueba: no se gastan tokens de embeddings."""
        dimension = _dimension(settings)
        guardados = await memoria.guardar(
            [_punto(ANA, "Prefiere el formulario 1092", [1.0] * dimension)], cliente
        )

        encontrados = await memoria.buscar(ANA, [1.0] * dimension, cliente=cliente)

        assert guardados == 1
        textos = [punto["texto"] for punto in encontrados if punto["username"] == ANA]
        assert "Prefiere el formulario 1092" in textos

    async def test_el_aislamiento_por_usuario_se_cumple_en_el_servidor(
        self, settings: Settings, cliente: AsyncQdrantClient
    ) -> None:
        dimension = _dimension(settings)
        await memoria.guardar(
            [
                _punto(ANA, "memoria de Ana", [1.0] * dimension),
                _punto(LUIS, "memoria de Luis", [1.0] * dimension),
            ],
            cliente,
        )

        de_ana = await memoria.buscar(ANA, [1.0] * dimension, cliente=cliente)

        assert de_ana, "la búsqueda debe devolver algo"
        assert all(punto["username"] == ANA for punto in de_ana), "nunca memoria de otro usuario"

    async def test_borrar_deja_intacta_la_memoria_del_otro(
        self, settings: Settings, cliente: AsyncQdrantClient
    ) -> None:
        dimension = _dimension(settings)
        await memoria.guardar(
            [
                _punto(ANA, "se va", [0.0, 1.0] + [0.0] * (dimension - 2)),
                _punto(LUIS, "se queda", [0.0, 1.0] + [0.0] * (dimension - 2)),
            ],
            cliente,
        )

        await memoria.borrar(ANA, cliente=cliente)

        assert await memoria.buscar(ANA, [1.0] * dimension, cliente=cliente) == []
        assert await memoria.buscar(LUIS, [1.0] * dimension, cliente=cliente) != []


class TestEmbeddingsReales:
    """Una llamada real: el modelo responde y la dimensión cuadra."""

    async def test_el_modelo_devuelve_la_dimension_configurada(self, settings: Settings) -> None:
        cliente = ClienteDeEmbeddings(settings)
        if not cliente.configurado:
            pytest.skip("OPENAI_API_KEY no configurada")

        vectores = await cliente.embeber(["¿Cuántos comprobantes rechazados hay?"])

        assert len(vectores) == 1
        assert len(vectores[0]) == settings.embeddings_vector_size
        assert all(isinstance(valor, float) for valor in vectores[0][:5])
        await cliente.cerrar()
