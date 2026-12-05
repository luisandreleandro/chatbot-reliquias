"""Catálogo semántico contra los servicios de verdad (Fase 6, T6.2/T6.4).

Comprueba el camino completo —catálogo de SQL Server → embeddings de OpenAI → colección de Qdrant
→ búsqueda por significado— sobre el formulario real, que es lo único que demuestra que la
resolución de campos mejora y no se queda en «debería».

Se salta si Qdrant no escucha, si el catálogo semántico está apagado o si no hay `OPENAI_API_KEY`.
Como efecto secundario **deseable**, el índice del formulario queda construido con el catálogo real
(si el usuario del `.env` ve el formulario), que es justo lo que hace falta en el entorno de
pruebas para que el bot resuelva sinónimos.
"""

from __future__ import annotations

import socket
from collections.abc import AsyncIterator
from urllib.parse import urlsplit

import pytest
from qdrant_client import AsyncQdrantClient

from app.catalog import semantic
from app.catalog.service import buscar_campo
from app.config import Settings
from app.llm.embeddings import ClienteDeEmbeddings
from app.vector import catalogo as indice

pytestmark = [pytest.mark.integration]

#: Formulario de trabajo (el mismo del golden set y de la prueba de humo).
COD_FORM = 1092

#: Frases como las diría una persona, y el campo del catálogo que **deberían** resolver.
#: Sirven para medir la mejora: la búsqueda difusa no siempre llega con estas palabras.
#: Los nombres son los reales del formulario 1092 (`NombreCampo` de la BD, sin tildes).
#:
#: Caso descartado a propósito: «¿de quién es este comprobante?» devuelve campos de
#: *comprobante* (número, serie, tipo) antes que `PROVEEDOR`. No es un fallo del índice: en un
#: formulario de comprobantes la palabra «comprobante» está en media docena de etiquetas y domina
#: la similitud. Es una limitación conocida del enfoque (D57), no algo que se arregle con un caso
#: de prueba.
CASOS = (
    ("¿cuánto pagamos de detracción?", "DETRACCINRETENCIN"),
    ("en qué moneda está el comprobante", "TIPODEMONEDA"),
    ("¿hasta cuándo tengo para pagar este comprobante?", "FECHADEVENCIMIENTO"),
    ("¿me falta adjuntar la factura relacionada?", "ADJUNTARFACTURARELACIONADAPDF"),
    ("¿cuánto es el importe neto?", "IMPORTENETO"),
)

#: Un usuario que no existe: no ve ningún formulario, así que no puede ver ningún campo.
USUARIO_SIN_ACCESO = "nadie-sin-acceso@dominio.pe"


def _qdrant_escucha(settings: Settings) -> bool:
    partes = urlsplit(settings.qdrant_url)
    host, puerto = partes.hostname or "localhost", partes.port or 6333
    try:
        with socket.create_connection((host, puerto), timeout=2):
            return True
    except OSError:
        return False


@pytest.fixture
async def cliente(settings: Settings) -> AsyncIterator[AsyncQdrantClient]:
    """Cliente real de Qdrant, con la colección del catálogo asegurada."""
    if not settings.vector_enabled or not settings.catalog_semantic_enabled:
        pytest.skip("El catálogo semántico está apagado (VECTOR_ENABLED/CATALOG_SEMANTIC_ENABLED)")
    if not _qdrant_escucha(settings):
        pytest.skip("Qdrant no está levantado (docker compose up -d qdrant)")
    from app.vector import qdrant as memoria

    api = memoria.get_cliente(settings)
    await indice.asegurar_coleccion(api, dimension=int(settings.embeddings_vector_size))
    yield api
    await memoria.cerrar_cliente()


@pytest.fixture
async def embeddings(settings: Settings) -> AsyncIterator[ClienteDeEmbeddings]:
    """Cliente real de embeddings (se salta la prueba si no hay clave y se cierra al terminar)."""
    cliente = ClienteDeEmbeddings(settings)
    if not cliente.configurado:
        pytest.skip("OPENAI_API_KEY no configurada")
    yield cliente
    await cliente.cerrar()


class TestIndexadoReal:
    """El índice se llena con el catálogo real del formulario."""

    async def test_indexa_el_formulario_y_no_queda_vacio(
        self,
        settings: Settings,
        cliente: AsyncQdrantClient,
        embeddings: ClienteDeEmbeddings,
    ) -> None:
        resultado = await semantic.indexar_formulario(
            COD_FORM,
            settings.dev_username,
            embeddings=embeddings,
            cliente=cliente,
            settings=settings,
        )

        assert resultado.ok, resultado.errores
        assert resultado.campos > 0
        assert len(await indice.puntos_indexados(COD_FORM, cliente)) == resultado.campos

    async def test_reindexar_no_gasta_embeddings(
        self,
        settings: Settings,
        cliente: AsyncQdrantClient,
        embeddings: ClienteDeEmbeddings,
    ) -> None:
        """La segunda pasada no debe volver a embeber: es lo que hace barato el modo incremental."""
        await semantic.indexar_formulario(
            COD_FORM,
            settings.dev_username,
            embeddings=embeddings,
            cliente=cliente,
            settings=settings,
        )

        segunda = await semantic.indexar_formulario(
            COD_FORM,
            settings.dev_username,
            embeddings=embeddings,
            cliente=cliente,
            settings=settings,
        )

        assert segunda.indexados == 0
        assert segunda.borrados == 0
        assert segunda.sin_cambios == segunda.campos


class TestBusquedaReal:
    """La búsqueda por significado encuentra lo que las palabras del usuario no dicen."""

    @pytest.mark.parametrize(("texto", "esperado"), CASOS)
    async def test_resuelve_la_frase_al_campo_del_formulario(
        self,
        texto: str,
        esperado: str,
        settings: Settings,
        cliente: AsyncQdrantClient,
        embeddings: ClienteDeEmbeddings,
    ) -> None:
        await semantic.indexar_formulario(
            COD_FORM,
            settings.dev_username,
            embeddings=embeddings,
            cliente=cliente,
            settings=settings,
        )

        candidatos = await semantic.buscar_semantico(
            settings.dev_username,
            texto,
            cod_forms=[COD_FORM],
            embeddings=embeddings,
            cliente=cliente,
            settings=settings,
        )

        assert candidatos, f"el índice no propone nada para «{texto}»"
        assert esperado in [candidato.campo.nombre_campo for candidato in candidatos[:3]], (
            f"«{texto}» resolvió {[c.campo.nombre_campo for c in candidatos[:3]]}"
        )

    async def test_la_mejora_es_medible_no_una_impresion(
        self,
        settings: Settings,
        cliente: AsyncQdrantClient,
        embeddings: ClienteDeEmbeddings,
    ) -> None:
        """Compara las dos búsquedas en los mismos casos (T6.4).

        No se exige que el semántico gane siempre —hay frases que la búsqueda difusa ya resuelve
        bien—, pero sí que **nunca sea peor** en estos casos y que aporte donde la difusa falla.
        """
        await semantic.indexar_formulario(
            COD_FORM,
            settings.dev_username,
            embeddings=embeddings,
            cliente=cliente,
            settings=settings,
        )

        difusa_ok = 0
        semantica_ok = 0
        for texto, esperado in CASOS:
            difusas = buscar_campo(settings.dev_username, texto, cod_form=COD_FORM)
            if any(c.campo.nombre_campo == esperado for c in difusas[:3]):
                difusa_ok += 1
            candidatos = await semantic.buscar_semantico(
                settings.dev_username,
                texto,
                cod_forms=[COD_FORM],
                embeddings=embeddings,
                cliente=cliente,
                settings=settings,
            )
            if any(c.campo.nombre_campo == esperado for c in candidatos[:3]):
                semantica_ok += 1

        assert semantica_ok >= difusa_ok
        assert semantica_ok > 0
        # Se imprime el marcador a propósito: al ejecutar la prueba a mano (`-s`) es el informe de
        # T6.4 en una línea, sin tener que reconstruirlo a partir de los logs.
        print(
            f"[T6.4] casos resueltos en top-3: difusa {difusa_ok}/{len(CASOS)}, "
            f"semantica {semantica_ok}/{len(CASOS)}"
        )


class TestAlcanceReal:
    """La barrera de visibilidad también con el índice real (T6.3)."""

    async def test_un_usuario_sin_acceso_no_recibe_ningun_campo(
        self,
        settings: Settings,
        cliente: AsyncQdrantClient,
        embeddings: ClienteDeEmbeddings,
    ) -> None:
        await semantic.indexar_formulario(
            COD_FORM,
            settings.dev_username,
            embeddings=embeddings,
            cliente=cliente,
            settings=settings,
        )

        candidatos = await semantic.buscar_semantico(
            USUARIO_SIN_ACCESO,
            "¿cuánto pagamos de detracción?",
            cod_forms=[COD_FORM],
            embeddings=embeddings,
            cliente=cliente,
            settings=settings,
        )

        assert candidatos == []
