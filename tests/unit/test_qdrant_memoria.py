"""Aislamiento por usuario en la memoria vectorial (T4.2b).

Se usa el modo **en memoria** de `qdrant-client`: mismo código de filtros que contra el servidor,
sin necesidad de levantar Qdrant. La prueba clave es la de seguridad: el usuario A **nunca** ve ni
borra la memoria del usuario B, ni siquiera pasando el identificador exacto.
"""

from __future__ import annotations

import uuid

import pytest
from qdrant_client import AsyncQdrantClient

from app.vector import qdrant as memoria

ANA = "ana@dominio.pe"
LUIS = "luis@dominio.pe"
DIMENSION = 4


@pytest.fixture
async def cliente() -> AsyncQdrantClient:
    """Qdrant local en memoria (se descarta al terminar la prueba)."""
    api = AsyncQdrantClient(location=":memory:")
    await memoria.asegurar_coleccion(api, dimension=DIMENSION)
    yield api
    await api.close()


def _punto(
    username: str, vector: list[float], texto: str, **extra: object
) -> memoria.PuntoDeMemoria:
    return memoria.PuntoDeMemoria(
        vector=vector,
        username=username,
        texto=texto,
        tipo="hecho",
        **extra,  # type: ignore[arg-type]
    )


class TestColeccion:
    """La colección se crea con la dimensión y la distancia correctas."""

    async def test_crea_la_coleccion_si_no_existe(self, cliente: AsyncQdrantClient) -> None:
        informacion = await cliente.get_collection(memoria.COLECCION_MEMORIA)

        assert informacion.config.params.vectors.size == DIMENSION
        assert informacion.config.params.vectors.distance.value == "Cosine"

    async def test_asegurar_la_coleccion_es_idempotente(self, cliente: AsyncQdrantClient) -> None:
        await memoria.asegurar_coleccion(cliente, dimension=DIMENSION)
        await memoria.asegurar_coleccion(cliente, dimension=DIMENSION)

        assert await cliente.collection_exists(memoria.COLECCION_MEMORIA)


class TestGuardarYBuscar:
    """Guardar y recuperar memoria del propio usuario."""

    async def test_recupera_lo_guardado(self, cliente: AsyncQdrantClient) -> None:
        await memoria.guardar(
            [_punto(ANA, [1.0, 0.0, 0.0, 0.0], "Prefiere el formulario 1092")], cliente
        )

        encontrados = await memoria.buscar(ANA, [1.0, 0.0, 0.0, 0.0], cliente=cliente)

        assert len(encontrados) == 1
        assert encontrados[0]["texto"] == "Prefiere el formulario 1092"
        assert encontrados[0]["username"] == ANA
        assert encontrados[0]["score"] == pytest.approx(1.0, abs=1e-6)

    async def test_ordena_por_similitud(self, cliente: AsyncQdrantClient) -> None:
        await memoria.guardar(
            [
                _punto(ANA, [1.0, 0.0, 0.0, 0.0], "igual"),
                _punto(ANA, [0.0, 1.0, 0.0, 0.0], "ortogonal"),
            ],
            cliente,
        )

        encontrados = await memoria.buscar(ANA, [1.0, 0.0, 0.0, 0.0], limite=2, cliente=cliente)

        assert [punto["texto"] for punto in encontrados] == ["igual", "ortogonal"]

    async def test_filtra_por_tipo(self, cliente: AsyncQdrantClient) -> None:
        await memoria.guardar(
            [
                _punto(ANA, [1.0, 0.0, 0.0, 0.0], "prefiere 1092"),
                memoria.PuntoDeMemoria(
                    vector=[1.0, 0.0, 0.0, 0.0],
                    username=ANA,
                    texto="alias: el checklist",
                    tipo="alias",
                ),
            ],
            cliente,
        )

        encontrados = await memoria.buscar(
            ANA, [1.0, 0.0, 0.0, 0.0], tipos=["alias"], cliente=cliente
        )

        assert [punto["texto"] for punto in encontrados] == ["alias: el checklist"]

    async def test_sin_puntos_no_hace_nada(self, cliente: AsyncQdrantClient) -> None:
        assert await memoria.guardar([], cliente) == 0

    async def test_el_payload_no_lleva_datos_de_registros(self, cliente: AsyncQdrantClient) -> None:
        """D14: la memoria guarda lo que el usuario dice, nunca valores de registros."""
        punto = _punto(ANA, [1.0, 0.0, 0.0, 0.0], "Prefiere el formulario 1092")

        assert set(punto.payload()) == {
            "username",
            "tipo",
            "texto",
            "pg_id",
            "importancia",
            "creada_en",
        }


class TestAislamientoPorUsuario:
    """RF-24: la memoria de un usuario jamás aparece en la consulta de otro."""

    @pytest.fixture
    async def sembrado(self, cliente: AsyncQdrantClient) -> AsyncQdrantClient:
        await memoria.guardar(
            [
                _punto(ANA, [1.0, 0.0, 0.0, 0.0], "secreto de Ana"),
                _punto(LUIS, [1.0, 0.0, 0.0, 0.0], "secreto de Luis"),
            ],
            cliente,
        )
        return cliente

    async def test_cada_usuario_solo_ve_lo_suyo(self, sembrado: AsyncQdrantClient) -> None:
        de_ana = await memoria.buscar(ANA, [1.0, 0.0, 0.0, 0.0], cliente=sembrado)
        de_luis = await memoria.buscar(LUIS, [1.0, 0.0, 0.0, 0.0], cliente=sembrado)

        assert [punto["texto"] for punto in de_ana] == ["secreto de Ana"]
        assert [punto["texto"] for punto in de_luis] == ["secreto de Luis"]

    async def test_un_usuario_sin_memoria_no_recibe_nada(self, sembrado: AsyncQdrantClient) -> None:
        assert (
            await memoria.buscar("nadie@dominio.pe", [1.0, 0.0, 0.0, 0.0], cliente=sembrado) == []
        )

    async def test_borrar_solo_afecta_a_los_puntos_del_usuario(
        self, sembrado: AsyncQdrantClient
    ) -> None:
        await memoria.borrar(ANA, cliente=sembrado)

        assert await memoria.buscar(ANA, [1.0, 0.0, 0.0, 0.0], cliente=sembrado) == []
        assert len(await memoria.buscar(LUIS, [1.0, 0.0, 0.0, 0.0], cliente=sembrado)) == 1

    async def test_borrar_con_el_id_de_otro_no_borra_nada(
        self, sembrado: AsyncQdrantClient
    ) -> None:
        fila_de_luis = uuid.uuid4()
        await memoria.guardar(
            [_punto(LUIS, [0.0, 1.0, 0.0, 0.0], "otra de Luis", pg_id=fila_de_luis)], sembrado
        )

        await memoria.borrar(ANA, pg_ids=[fila_de_luis], cliente=sembrado)

        assert len(await memoria.buscar(LUIS, [0.0, 1.0, 0.0, 0.0], cliente=sembrado)) == 2

    async def test_borrar_por_fila_borra_solo_esa(self, sembrado: AsyncQdrantClient) -> None:
        fila = uuid.uuid4()
        await memoria.guardar(
            [
                _punto(ANA, [0.0, 1.0, 0.0, 0.0], "una", pg_id=fila),
                _punto(ANA, [0.0, 0.0, 1.0, 0.0], "otra", pg_id=uuid.uuid4()),
            ],
            sembrado,
        )

        await memoria.borrar(ANA, pg_ids=[fila], cliente=sembrado)

        restantes = await memoria.buscar(ANA, [1.0, 0.0, 0.0, 0.0], limite=5, cliente=sembrado)
        assert {punto["texto"] for punto in restantes} == {"secreto de Ana", "otra"}


class TestFiltroObligatorio:
    """El filtro de usuario se construye en un único sitio y siempre."""

    def test_el_filtro_lleva_el_username(self) -> None:
        filtro = memoria.filtro_de_usuario(ANA)

        assert filtro.must is not None
        condicion = filtro.must[0]
        assert condicion.key == "username"
        assert condicion.match.value == ANA  # type: ignore[union-attr]
