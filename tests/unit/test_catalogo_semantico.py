"""Catálogo semántico de campos: índice, incremental y barrera de seguridad (T6.1–T6.3).

Se usa el modo **en memoria** de `qdrant-client` (mismos filtros que contra el servidor) y un
cliente de embeddings de mentira que devuelve el vector asignado a cada texto, para poder decidir
la similitud en la prueba en lugar de depender del modelo.

La prueba que más importa es la de **alcance**: el índice puede ayudar a resolver mejor un campo,
pero jamás puede enseñarle a alguien un campo que su propio catálogo no muestra.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Sequence

import pytest
from qdrant_client import AsyncQdrantClient

from app.catalog import semantic
from app.catalog.service import CoincidenciaCampo, FormularioInfo
from app.config import Settings
from app.db.detalle_repo import CampoCatalogo, ValorDeLista
from app.security.gate import UserContext
from app.tools.base import EstadoDeTurno, ToolContext
from app.tools.data import catalogo as tool_catalogo
from app.tools.data._comun import CODIGO_CAMPO_NO_RECONOCIDO, FalloDeTool
from app.vector import catalogo as indice

DIMENSION = 4
INDEXADOR = "indexador@dominio.pe"
RESTRINGIDO = "restringido@dominio.pe"
CONSULTA = "¿cuánto pagamos de detracción este mes?"

COMPROBANTES = FormularioInfo(cod_form=1092, nombre="Registro de Comprobantes", prefijo="COM1")

CAMPOS = (
    CampoCatalogo(
        nombre_campo="IMPORTE",
        etiqueta="Importe total",
        tipo_dato="NUMERIC",
        posicion="CABECERA",
        grupo="Datos del comprobante",
    ),
    CampoCatalogo(
        nombre_campo="MONEDA",
        etiqueta="Tipo de moneda",
        tipo_dato="TEXT",
        posicion="CABECERA",
        grupo="Datos del comprobante",
        tiene_lista=True,
    ),
    CampoCatalogo(
        nombre_campo="DETRACCION",
        etiqueta="Detracción / Retención (%)",
        tipo_dato="NUMERIC",
        posicion="CABECERA",
        grupo="Datos de la detracción",
    ),
)

VALORES = {
    "MONEDA": (
        ValorDeLista(codigo="USD", mostrado="Dólares americanos (USD)"),
        ValorDeLista(codigo="PEN", mostrado="Soles (PEN)"),
    )
}

#: Vector asignado a cada palabra: lo que hace que una búsqueda "encuentre" un campo concreto.
VECTORES = {
    "importe": [1.0, 0.0, 0.0, 0.0],
    "moneda": [0.0, 1.0, 0.0, 0.0],
    "detraccion": [0.0, 0.0, 1.0, 0.0],
}


def _campo(nombre: str, *, etiqueta: str, grupo: str = "") -> CampoCatalogo:
    """Campo de prueba con lo mínimo obligatorio."""
    return CampoCatalogo(
        nombre_campo=nombre,
        etiqueta=etiqueta,
        tipo_dato="TEXT",
        posicion="CABECERA",
        grupo=grupo,
    )


def _sin_tildes(texto: str) -> str:
    """Texto comparable con las claves de `VECTORES` (minúsculas y sin tildes)."""
    return "".join(
        caracter
        for caracter in unicodedata.normalize("NFD", texto.lower())
        if unicodedata.category(caracter) != "Mn"
    )


class EmbeddingsFalsos:
    """Cliente de embeddings cuya salida la decide la prueba.

    Devuelve el vector de la primera palabra clave de `VECTORES` que aparezca en el texto; si no
    hay ninguna, devuelve `por_defecto`. Así una prueba puede exigir «este texto se parece a este
    campo» sin llamar al modelo.
    """

    def __init__(self, *, por_defecto: list[float] | None = None, error: bool = False) -> None:
        self.por_defecto = por_defecto if por_defecto is not None else [0.25] * DIMENSION
        self.error = error
        self.llamadas: list[str] = []

    def _vector(self, texto: str) -> list[float]:
        self.llamadas.append(texto)
        limpio = _sin_tildes(texto)
        for clave, vector in VECTORES.items():
            if clave in limpio:
                return vector
        return self.por_defecto

    async def embeber(self, textos: Sequence[str]) -> list[list[float]]:
        return [self._vector(texto) for texto in textos]

    async def embeber_uno(self, texto: str) -> list[float] | None:
        if self.error:
            return None
        return self._vector(texto)


@pytest.fixture
async def cliente() -> AsyncQdrantClient:
    """Qdrant local en memoria (se descarta al terminar la prueba)."""
    api = AsyncQdrantClient(location=":memory:")
    await indice.asegurar_coleccion(api, dimension=DIMENSION)
    yield api
    await api.close()


@pytest.fixture
def settings() -> Settings:
    """Configuración de prueba: umbral bajo para que la similitud la decida el caso."""
    return Settings(  # type: ignore[arg-type]
        _env_file=None,  # type: ignore[call-arg]
        JWT_KEY="clave-de-prueba",
        EMBEDDINGS_VECTOR_SIZE=str(DIMENSION),
        CATALOG_SEMANTIC_MIN_SCORE="0.2",
        CATALOG_SEMANTIC_TOP_K="8",
    )


@pytest.fixture
def catalogo(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[CampoCatalogo]]:
    """Catálogo doble: cada usuario ve un subconjunto distinto de los mismos campos.

    El "indexador" ve los tres campos; el usuario restringido solo el importe (como alguien cuyos
    registros no tienen los otros datos). Es exactamente la situación que la barrera de
    visibilidad debe resolver sin dejar pasar nada. El diccionario devuelto permite cambiar el
    catálogo a mitad de una prueba (simular una etiqueta editada o un campo eliminado).
    """
    estado: dict[str, list[CampoCatalogo]] = {"campos": list(CAMPOS)}

    def campos(cod_form: int, username: str, **_: object) -> list[CampoCatalogo]:
        if cod_form != COMPROBANTES.cod_form:
            return list(estado["campos"])
        if username == RESTRINGIDO:
            return estado["campos"][:1]
        return list(estado["campos"])

    monkeypatch.setattr(semantic.service, "campos_de_formulario", campos)
    monkeypatch.setattr(
        semantic.service,
        "valores_de_lista_de_campo",
        lambda cod, user, campo, **_: list(VALORES.get(campo, ())),
    )
    return estado


class TestTextoDelCampo:
    """El texto indexado es lo que se compara: tiene que llevar todo cómo se nombra un campo."""

    def test_lleva_etiqueta_nombre_tecnico_y_seccion(self) -> None:
        texto = semantic.texto_del_campo(CAMPOS[2])

        assert CAMPOS[2].etiqueta in texto
        assert "DETRACCION" in texto
        assert "Datos de la detracción" in texto

    def test_lleva_los_valores_de_la_lista(self) -> None:
        """Sin los valores, «dólares» no encontraría el campo de moneda (RF-20)."""
        texto = semantic.texto_del_campo(CAMPOS[1], VALORES["MONEDA"])

        assert "Dólares americanos (USD)" in texto
        assert "Soles (PEN)" in texto

    def test_un_campo_sin_grupo_ni_lista_sigue_siendo_legible(self) -> None:
        texto = semantic.texto_del_campo(_campo("OBSERVACION", etiqueta="Observación"))

        assert texto.startswith('Campo "Observación"')
        assert "None" not in texto

    def test_la_similitud_se_lleva_a_la_escala_de_la_busqueda_difusa(self) -> None:
        assert semantic.score_desde_similitud(0.87) == pytest.approx(87.0)
        assert semantic.score_desde_similitud(-0.3) == 0.0
        assert semantic.score_desde_similitud(1.4) == 100.0


class TestIdentificadores:
    """Identificador y huella: lo que permite reindexar sin duplicar ni reembeber de más."""

    def test_el_identificador_es_estable(self) -> None:
        assert indice.id_de_campo(1092, "IMPORTE") == indice.id_de_campo(1092, " importe ")

    def test_el_identificador_distingue_formulario_y_campo(self) -> None:
        assert indice.id_de_campo(1092, "IMPORTE") != indice.id_de_campo(1121, "IMPORTE")
        assert indice.id_de_campo(1092, "IMPORTE") != indice.id_de_campo(1092, "MONEDA")

    def test_la_huella_cambia_con_el_texto(self) -> None:
        assert indice.hash_de_texto("Importe") != indice.hash_de_texto("Importe total")


def _punto(cod_form: int, nombre: str, vector: list[float] | None = None) -> indice.PuntoDeCampo:
    """Punto del catálogo de prueba."""
    return indice.PuntoDeCampo(
        vector=vector if vector is not None else [1.0, 0.0, 0.0, 0.0],
        cod_form=cod_form,
        nombre_campo=nombre,
        etiqueta=nombre,
        texto=nombre,
    )


class TestIndice:
    """Guardar, listar y borrar campos del índice."""

    async def test_guarda_y_recupera_la_huella_de_cada_campo(
        self, cliente: AsyncQdrantClient
    ) -> None:
        await indice.guardar([_punto(1092, "IMPORTE")], cliente=cliente)

        guardados = await indice.puntos_indexados(1092, cliente)

        assert set(guardados) == {"IMPORTE"}
        assert guardados["IMPORTE"] == indice.hash_de_texto("IMPORTE")

    async def test_la_busqueda_solo_mira_los_formularios_indicados(
        self, cliente: AsyncQdrantClient
    ) -> None:
        await indice.guardar([_punto(1092, "IMPORTE"), _punto(1121, "RESULTADO")], cliente=cliente)

        solo_checklist = await indice.buscar(
            [1.0, 0.0, 0.0, 0.0], [1121], min_score=0.0, cliente=cliente
        )

        assert [hallado.nombre_campo for hallado in solo_checklist] == ["RESULTADO"]

    async def test_sin_formularios_no_se_busca_nada(self, cliente: AsyncQdrantClient) -> None:
        """Lista vacía = filtro imposible: mejor no encontrar que encontrar de más."""
        await indice.guardar([_punto(1092, "IMPORTE")], cliente=cliente)

        assert await indice.buscar([1.0, 0.0, 0.0, 0.0], [], cliente=cliente) == []

    async def test_borra_solo_los_campos_indicados(self, cliente: AsyncQdrantClient) -> None:
        await indice.guardar([_punto(1092, "IMPORTE"), _punto(1092, "MONEDA")], cliente=cliente)

        await indice.borrar(1092, nombres=["MONEDA"], cliente=cliente)

        assert set(await indice.puntos_indexados(1092, cliente)) == {"IMPORTE"}

    async def test_borrar_sin_nombres_vacia_el_formulario_y_no_toca_otros(
        self, cliente: AsyncQdrantClient
    ) -> None:
        await indice.guardar([_punto(1092, "IMPORTE"), _punto(1121, "RESULTADO")], cliente=cliente)

        await indice.borrar(1092, cliente=cliente)

        assert await indice.puntos_indexados(1092, cliente) == {}
        assert set(await indice.puntos_indexados(1121, cliente)) == {"RESULTADO"}


class TestIndexadoIncremental:
    """Reindexar cuesta solo lo que cambió (T6.2)."""

    async def _indexar(
        self,
        cliente: AsyncQdrantClient,
        settings: Settings,
        embeddings: EmbeddingsFalsos | None = None,
    ) -> semantic.ResultadoDeIndexado:
        """Indexa el formulario 1092 con los dobles de la prueba."""
        return await semantic.indexar_formulario(
            1092,
            INDEXADOR,
            embeddings=embeddings if embeddings is not None else EmbeddingsFalsos(),
            cliente=cliente,
            settings=settings,
        )

    async def test_la_primera_vez_indexa_todos_los_campos(
        self, cliente: AsyncQdrantClient, settings: Settings, catalogo: dict[str, object]
    ) -> None:
        embeddings = EmbeddingsFalsos()

        resultado = await self._indexar(cliente, settings, embeddings)

        assert resultado.ok, resultado.errores
        assert resultado.campos == len(CAMPOS)
        assert resultado.indexados == len(CAMPOS)
        assert len(embeddings.llamadas) == len(CAMPOS)
        assert len(await indice.puntos_indexados(1092, cliente)) == len(CAMPOS)

    async def test_repetirlo_no_vuelve_a_embeber(
        self, cliente: AsyncQdrantClient, settings: Settings, catalogo: dict[str, object]
    ) -> None:
        await self._indexar(cliente, settings)

        embeddings = EmbeddingsFalsos()
        resultado = await self._indexar(cliente, settings, embeddings)

        assert resultado.indexados == 0
        assert resultado.sin_cambios == len(CAMPOS)
        assert embeddings.llamadas == []

    async def test_solo_reindexa_el_campo_que_cambio(
        self, cliente: AsyncQdrantClient, settings: Settings, catalogo: dict[str, object]
    ) -> None:
        await self._indexar(cliente, settings)
        # Se edita la etiqueta de un campo, como si alguien la hubiera cambiado en FormuFácil.
        catalogo["campos"] = [
            _campo("IMPORTE", etiqueta="Importe total del comprobante", grupo="Datos")
            if campo.nombre_campo == "IMPORTE"
            else campo
            for campo in CAMPOS
        ]

        embeddings = EmbeddingsFalsos()
        resultado = await self._indexar(cliente, settings, embeddings)

        assert resultado.indexados == 1
        assert resultado.sin_cambios == len(CAMPOS) - 1
        assert len(embeddings.llamadas) == 1
        assert "Importe total del comprobante" in embeddings.llamadas[0]

    async def test_un_campo_que_desaparece_se_borra_del_indice(
        self, cliente: AsyncQdrantClient, settings: Settings, catalogo: dict[str, object]
    ) -> None:
        await self._indexar(cliente, settings)
        catalogo["campos"] = [campo for campo in CAMPOS if campo.nombre_campo != "DETRACCION"]

        resultado = await self._indexar(cliente, settings)

        assert resultado.borrados == 1
        assert "DETRACCION" not in await indice.puntos_indexados(1092, cliente)

    async def test_sin_embeddings_falla_claro_pero_no_lanza(
        self, cliente: AsyncQdrantClient, settings: Settings, catalogo: dict[str, object]
    ) -> None:
        resultado = await semantic.indexar_formulario(
            1092, INDEXADOR, embeddings=None, cliente=cliente, settings=settings
        )

        assert not resultado.ok
        assert any("embeddings" in error.lower() for error in resultado.errores)

    async def test_desactivado_no_indexa_nada(
        self, cliente: AsyncQdrantClient, catalogo: dict[str, object]
    ) -> None:
        apagado = Settings(  # type: ignore[arg-type]
            _env_file=None,  # type: ignore[call-arg]
            JWT_KEY="clave-de-prueba",
            CATALOG_SEMANTIC_ENABLED="false",
        )

        resultado = await self._indexar(cliente, apagado)

        assert not resultado.ok
        assert "desactivado" in resultado.errores[0]

    async def test_un_usuario_sin_campos_se_avisa_sin_romper(
        self, cliente: AsyncQdrantClient, settings: Settings, catalogo: dict[str, object]
    ) -> None:
        catalogo["campos"] = []

        resultado = await self._indexar(cliente, settings)

        assert not resultado.ok
        assert "no ve campos" in resultado.errores[0]

    async def test_el_payload_no_lleva_valores_de_registros(
        self, cliente: AsyncQdrantClient, settings: Settings, catalogo: dict[str, object]
    ) -> None:
        """D14: el índice guarda metadatos del formulario, nunca datos de un registro."""
        await self._indexar(cliente, settings)

        puntos, _ = await cliente.scroll(
            collection_name=indice.COLECCION_CATALOGO, limit=10, with_payload=True
        )

        assert len(puntos) == len(CAMPOS)
        for punto in puntos:
            assert set(punto.payload or {}) == {
                "cod_form",
                "nombre_campo",
                "etiqueta",
                "grupo",
                "tipo_dato",
                "texto",
                "hash",
            }


async def _buscar(
    cliente: AsyncQdrantClient,
    settings: Settings,
    username: str,
    texto: str,
    cod_forms: list[int],
    *,
    embeddings: EmbeddingsFalsos | None = None,
) -> list[CoincidenciaCampo]:
    """Indexa el catálogo y busca: el camino completo de la Fase 6."""
    await semantic.indexar_formulario(
        1092, INDEXADOR, embeddings=EmbeddingsFalsos(), cliente=cliente, settings=settings
    )
    return await semantic.buscar_semantico(
        username,
        texto,
        cod_forms=cod_forms,
        embeddings=embeddings if embeddings is not None else EmbeddingsFalsos(),
        cliente=cliente,
        settings=settings,
    )


class TestBusquedaSemantica:
    """Resolver un campo por significado, siempre dentro de lo visible (T6.3)."""

    async def test_encuentra_el_campo_por_su_significado(
        self, cliente: AsyncQdrantClient, settings: Settings, catalogo: dict[str, object]
    ) -> None:
        candidatos = await _buscar(cliente, settings, INDEXADOR, CONSULTA, [1092])

        assert candidatos
        assert candidatos[0].campo.nombre_campo == "DETRACCION"
        assert candidatos[0].score == pytest.approx(100.0)

    async def test_los_valores_de_lista_viajan_con_el_candidato(
        self, cliente: AsyncQdrantClient, settings: Settings, catalogo: dict[str, object]
    ) -> None:
        candidatos = await _buscar(cliente, settings, INDEXADOR, "¿en qué moneda está?", [1092])

        assert candidatos[0].campo.nombre_campo == "MONEDA"
        assert [v.mostrado for v in candidatos[0].valores_lista] == [
            "Dólares americanos (USD)",
            "Soles (PEN)",
        ]

    async def test_un_campo_que_el_usuario_no_ve_se_descarta(
        self, cliente: AsyncQdrantClient, settings: Settings, catalogo: dict[str, object]
    ) -> None:
        """La barrera de seguridad: el índice no puede enseñar lo que su catálogo no muestra."""
        candidatos = await _buscar(cliente, settings, RESTRINGIDO, CONSULTA, [1092])

        assert candidatos == []

    async def test_solo_busca_en_los_formularios_indicados(
        self, cliente: AsyncQdrantClient, settings: Settings, catalogo: dict[str, object]
    ) -> None:
        """El otro formulario no está indexado y, además, no está entre los permitidos."""
        candidatos = await _buscar(cliente, settings, INDEXADOR, CONSULTA, [1121])

        assert candidatos == []

    async def test_sin_candidatos_suficientemente_parecidos_no_devuelve_nada(
        self, cliente: AsyncQdrantClient, catalogo: dict[str, object]
    ) -> None:
        estricto = Settings(  # type: ignore[arg-type]
            _env_file=None,  # type: ignore[call-arg]
            JWT_KEY="clave-de-prueba",
            EMBEDDINGS_VECTOR_SIZE=str(DIMENSION),
            CATALOG_SEMANTIC_MIN_SCORE="0.99",
        )

        candidatos = await _buscar(
            cliente,
            estricto,
            INDEXADOR,
            "algo que no se parece a nada del formulario",
            [1092],
            embeddings=EmbeddingsFalsos(por_defecto=[0.1, 0.1, 0.1, 0.1]),
        )

        assert candidatos == []

    async def test_sin_embeddings_no_hay_busqueda(
        self, cliente: AsyncQdrantClient, settings: Settings, catalogo: dict[str, object]
    ) -> None:
        candidatos = await _buscar(
            cliente, settings, INDEXADOR, CONSULTA, [1092], embeddings=EmbeddingsFalsos(error=True)
        )

        assert candidatos == []

    async def test_sin_formularios_no_hay_busqueda(
        self, cliente: AsyncQdrantClient, settings: Settings, catalogo: dict[str, object]
    ) -> None:
        assert await _buscar(cliente, settings, INDEXADOR, CONSULTA, []) == []


# --------------------------------------------------------------------------- la tool


def _ctx(*, embeddings: object | None, vector: object | None) -> ToolContext:
    """Contexto de turno con un solo formulario habilitado."""
    return ToolContext(
        username=INDEXADOR,
        user_context=UserContext(
            username=INDEXADOR, es_aprobador=False, formularios=(COMPROBANTES,)
        ),
        settings=Settings(  # type: ignore[arg-type]
            _env_file=None,  # type: ignore[call-arg]
            JWT_KEY="clave-de-prueba",
            CATALOG_SEMANTIC_MIN_SCORE="0.2",
        ),
        estado=EstadoDeTurno(cod_form=1092),
        embeddings=embeddings,
        vector=vector,
    )


def _coincidencia(nombre: str, *, score: float = 90.0) -> CoincidenciaCampo:
    """Coincidencia de un campo de prueba."""
    campo = next(campo for campo in CAMPOS if campo.nombre_campo == nombre)
    return CoincidenciaCampo(campo=campo, score=score)


class TestToolBuscarCampo:
    """El fallback semántico dentro de `buscar_campo` (T6.3)."""

    async def test_si_la_busqueda_difusa_acierta_no_se_toca_el_indice(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            tool_catalogo, "resolver_campo", lambda *a, **k: _coincidencia("IMPORTE")
        )
        usado = False

        async def semantico(*_a: object, **_k: object) -> list[CoincidenciaCampo]:
            nonlocal usado
            usado = True
            return []

        monkeypatch.setattr(tool_catalogo, "campos_semanticos", semantico)

        resultado = await tool_catalogo.BuscarCampoTool().run(
            _ctx(embeddings=EmbeddingsFalsos(), vector=object()),
            tool_catalogo.ArgsBuscarCampo(texto="importe"),
        )

        assert resultado.ok
        assert resultado.meta["metodo"] == "difusa"
        assert usado is False

    async def test_si_la_busqueda_difusa_no_reconoce_nada_entra_el_semantico(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def falla(*_a: object, **_k: object) -> CoincidenciaCampo:
            raise FalloDeTool(CODIGO_CAMPO_NO_RECONOCIDO, "No encuentro un campo que se parezca.")

        async def semantico(*_a: object, **_k: object) -> list[CoincidenciaCampo]:
            return [_coincidencia("DETRACCION"), _coincidencia("MONEDA", score=50.0)]

        monkeypatch.setattr(tool_catalogo, "resolver_campo", falla)
        monkeypatch.setattr(tool_catalogo, "campos_semanticos", semantico)

        resultado = await tool_catalogo.BuscarCampoTool().run(
            _ctx(embeddings=EmbeddingsFalsos(), vector=object()),
            tool_catalogo.ArgsBuscarCampo(texto="cuánto pagamos de detracción"),
        )

        assert resultado.ok
        assert resultado.meta["metodo"] == "semantico"
        assert [dato["nombre_campo"] for dato in resultado.data] == ["DETRACCION", "MONEDA"]

    async def test_si_ninguna_de_las_dos_encuentra_nada_lo_dice_con_sugerencias(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def falla(*_a: object, **_k: object) -> CoincidenciaCampo:
            raise FalloDeTool(
                CODIGO_CAMPO_NO_RECONOCIDO,
                "No encuentro un campo que se parezca a 'color' en este formulario.",
                ["Importe total (IMPORTE)"],
            )

        async def semantico(*_a: object, **_k: object) -> list[CoincidenciaCampo]:
            return []

        monkeypatch.setattr(tool_catalogo, "resolver_campo", falla)
        monkeypatch.setattr(tool_catalogo, "campos_semanticos", semantico)

        resultado = await tool_catalogo.BuscarCampoTool().run(
            _ctx(embeddings=EmbeddingsFalsos(), vector=object()),
            tool_catalogo.ArgsBuscarCampo(texto="color"),
        )

        assert not resultado.ok
        assert resultado.error is not None
        assert resultado.error.code == CODIGO_CAMPO_NO_RECONOCIDO
        assert resultado.error.suggestions == ["Importe total (IMPORTE)"]

    async def test_sin_embeddings_ni_indice_la_tool_sigue_funcionando_con_la_difusa(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Sin catálogo semántico el bot no empeora: resuelve como antes (D14)."""
        monkeypatch.setattr(
            tool_catalogo, "resolver_campo", lambda *a, **k: _coincidencia("MONEDA")
        )

        resultado = await tool_catalogo.BuscarCampoTool().run(
            _ctx(embeddings=None, vector=None), tool_catalogo.ArgsBuscarCampo(texto="moneda")
        )

        assert resultado.ok
        assert resultado.meta["metodo"] == "difusa"
