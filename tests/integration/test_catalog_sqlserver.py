"""Pruebas de integración del catálogo contra SQL Server real (T1.3).

Verifica la resolución de formularios (incluido el prefijo `COM1`), los campos y valores de
lista, la búsqueda difusa de campos (RF-21) y la caché TTL.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator

import pytest
from sqlalchemy import Engine

from app.catalog import service
from app.config import Settings
from app.db import contexto_repo
from app.db.pg import dispose_pg, sesion_de_pg

pytestmark = pytest.mark.integration

COD_FORM_COMPROBANTES = 1092
COD_FORM_CHECKLIST = 1121


@pytest.fixture(autouse=True)
def _cache_limpia() -> None:
    """Cada prueba parte de una caché vacía para poder medir aciertos/fallos."""
    service.limpiar_cache()


async def _cargar_contexto(settings: Settings) -> None:
    """Lleva a la caché el contexto real de los formularios y cierra la pool de PostgreSQL.

    Se cierra en el **mismo** bucle a propósito: el motor guarda conexiones atadas al bucle que las
    creó (ver `_cerrar_pg` en `conftest.py`).
    """
    try:
        async with sesion_de_pg(settings) as sesion:
            await contexto_repo.refrescar(sesion)
    finally:
        await dispose_pg()


@pytest.fixture
def vocabulario_de_la_base(migrado: Settings) -> Iterator[None]:
    """Vocabulario del formulario cargado **desde PostgreSQL**, como en producción (T10.7).

    Desde T10.7 el vocabulario que resuelve «monto» → *Importe* vive en `contexto_formulario` y no
    en código, así que `buscar_campo` solo lo ve si alguien lo cargó antes (lo hacen el arranque de
    la API y cada turno). Aquí se carga de la misma fuente que en producción —la base de datos—; si
    el formulario no tuviera contexto, la prueba se salta diciendo cómo cargarlo.
    """
    contexto_repo.invalidar()
    asyncio.run(_cargar_contexto(migrado))
    if not contexto_repo.terminos(COD_FORM_COMPROBANTES):
        pytest.skip(
            "el formulario 1092 no tiene contexto cargado; aplica "
            "migrations/sql/03_actualizar_contexto_formulario.sql"
        )
    yield
    contexto_repo.invalidar()


class TestFormulariosHabilitados:
    """`cUsaChatbot='1'` define el alcance del usuario."""

    def test_lista_los_formularios_del_usuario(self, sqlserver: Engine, username: str) -> None:
        formularios = service.formularios_habilitados(username, engine=sqlserver)
        codigos = {f.cod_form for f in formularios}

        assert codigos == {COD_FORM_COMPROBANTES, COD_FORM_CHECKLIST}

    def test_el_prefijo_del_1092_es_com1(self, sqlserver: Engine, username: str) -> None:
        formularios = service.formularios_habilitados(username, engine=sqlserver)
        comprobantes = next(f for f in formularios if f.cod_form == COD_FORM_COMPROBANTES)

        assert comprobantes.prefijo == "COM1"
        assert comprobantes.nombre == "Registro de Comprobantes"


class TestResolucionDeFormulario:
    """RF-3: código explícito, prefijo del correlativo o nombre."""

    @pytest.mark.parametrize(
        ("correlativo", "esperado"),
        [
            ("COM1000000011", COD_FORM_COMPROBANTES),
            ("COM1000000423", COD_FORM_COMPROBANTES),
            ("com1000000011", COD_FORM_COMPROBANTES),
            ("CHV0000000001", COD_FORM_CHECKLIST),
        ],
    )
    def test_infiere_el_formulario_por_el_correlativo(
        self, sqlserver: Engine, username: str, correlativo: str, esperado: int
    ) -> None:
        formulario = service.formulario_de_correlativo(username, correlativo, engine=sqlserver)

        assert formulario is not None
        assert formulario.cod_form == esperado

    def test_correlativo_desconocido(self, sqlserver: Engine, username: str) -> None:
        assert (
            service.formulario_de_correlativo(username, "XXX0000000001", engine=sqlserver) is None
        )

    def test_por_codigo(self, sqlserver: Engine, username: str) -> None:
        formulario = service.resolver_formulario(
            username, cod_form=COD_FORM_COMPROBANTES, engine=sqlserver
        )

        assert formulario is not None
        assert formulario.nombre == "Registro de Comprobantes"

    def test_codigo_no_habilitado_devuelve_none(self, sqlserver: Engine, username: str) -> None:
        assert service.resolver_formulario(username, cod_form=9999, engine=sqlserver) is None

    def test_por_nombre_del_formulario(self, sqlserver: Engine, username: str) -> None:
        formulario = service.resolver_formulario(
            username, texto="checklist de cumplimiento", engine=sqlserver
        )

        assert formulario is not None
        assert formulario.cod_form == COD_FORM_CHECKLIST


class TestCampos:
    """Catálogo de campos y valores de lista."""

    def test_campos_del_1092(self, sqlserver: Engine, username: str) -> None:
        campos = service.campos_de_formulario(COD_FORM_COMPROBANTES, username, engine=sqlserver)
        por_nombre = {campo.nombre_campo: campo for campo in campos}

        assert len(campos) == 34
        assert por_nombre["TIPODECOMPROBANTE"].tiene_lista is True
        assert por_nombre["IMPORTE"].tiene_lista is False
        assert por_nombre["TIPODECOMPROBANTE"].tipo_dato == "TEXT"

    def test_campos_de_cabecera_y_secciones_del_1121(
        self, sqlserver: Engine, username: str
    ) -> None:
        """Verificación de T1.3: los campos de cabecera y las secciones del checklist.

        Se comprueba que estén **todos** los esperados, no el total exacto: si el formulario gana
        campos (pasa: los datos cambian), el catálogo debe crecer sin romper la verificación.
        """
        campos = service.campos_de_formulario(COD_FORM_CHECKLIST, username, engine=sqlserver)

        assert len(campos) >= 37
        assert sum(1 for campo in campos if campo.posicion == "CABECERA") >= 15
        secciones = {campo.grupo for campo in campos if campo.tipo_dato == "CHECKLIST"}
        assert secciones >= {
            "COMPROMISOS SOCIALES",
            "CUMPLIMIENTO LABORAL Y PREVISIONAL",
            "GARANTÍAS, SEGUROS Y OBLIGACIONES CONTRACTUALES",
            "MEDIO AMBIENTE",
        }
        assert any("SSO" in seccion for seccion in secciones), secciones

    def test_valores_de_lista(self, sqlserver: Engine, username: str) -> None:
        valores = service.valores_de_lista_de_campo(
            COD_FORM_COMPROBANTES, username, "TIPODECOMPROBANTE", engine=sqlserver
        )
        mapa = {valor.codigo: valor.mostrado for valor in valores}

        assert mapa["R1"] == "RECIBO POR HONORARIOS"
        assert mapa["01"] == "FACTURA"
        assert mapa["07"] == "NOTA DE CREDITO"

    def test_resuelve_el_valor_mostrado_desde_texto_libre(
        self, sqlserver: Engine, username: str
    ) -> None:
        valor = service.resolver_valor_de_lista(
            COD_FORM_COMPROBANTES, username, "TIPODEMONEDA", "dólares", engine=sqlserver
        )

        assert valor is not None
        assert valor.codigo == "USD"
        assert valor.mostrado == "Dólares americanos (USD)"

    def test_resuelve_honorarios(self, sqlserver: Engine, username: str) -> None:
        valor = service.resolver_valor_de_lista(
            COD_FORM_COMPROBANTES,
            username,
            "TIPODECOMPROBANTE",
            "recibo por honorarios",
            engine=sqlserver,
        )

        assert valor is not None
        assert valor.mostrado == "RECIBO POR HONORARIOS"

    def test_valor_inexistente(self, sqlserver: Engine, username: str) -> None:
        valor = service.resolver_valor_de_lista(
            COD_FORM_COMPROBANTES, username, "TIPODEMONEDA", "bitcoins", engine=sqlserver
        )

        assert valor is None

    def test_estados_del_formulario(self, sqlserver: Engine, username: str) -> None:
        estados = service.estados_de_formulario(COD_FORM_COMPROBANTES, username, engine=sqlserver)

        assert "RECHAZADO" in estados
        assert "ANULADO" in estados


class TestBuscarCampo:
    """RF-21: el usuario pregunta por un fragmento de la etiqueta."""

    def test_fragmento_de_detraccion(self, sqlserver: Engine, username: str) -> None:
        coincidencias = service.buscar_campo(
            username,
            "los comprobantes que están afectos a detracción",
            cod_form=COD_FORM_COMPROBANTES,
            engine=sqlserver,
        )

        assert coincidencias
        assert coincidencias[0].campo.nombre_campo == "ELCOMPROBANTEQUEESTPRESENTANDO"
        assert coincidencias[0].campo.tiene_lista is True

    def test_nombre_de_columna_de_la_etiqueta_larga(self, sqlserver: Engine, username: str) -> None:
        coincidencias = service.buscar_campo(
            username,
            "Ha realizado el pago de la autodetracción",
            cod_form=COD_FORM_COMPROBANTES,
            engine=sqlserver,
        )

        assert coincidencias
        assert coincidencias[0].campo.nombre_campo == "HAREALIZADOELPAGODELAAUTODETRA"

    def test_texto_por_el_valor_de_la_lista(self, sqlserver: Engine, username: str) -> None:
        coincidencias = service.buscar_campo(
            username, "dólares", cod_form=COD_FORM_COMPROBANTES, engine=sqlserver
        )

        assert coincidencias
        assert coincidencias[0].campo.nombre_campo == "TIPODEMONEDA"

    def test_campo_del_checklist(self, sqlserver: Engine, username: str) -> None:
        coincidencias = service.buscar_campo(
            username, "monto bruto valorizado", cod_form=COD_FORM_CHECKLIST, engine=sqlserver
        )

        assert coincidencias
        assert coincidencias[0].campo.nombre_campo == "MONTOBRUTOVALORIZADO"
        assert coincidencias[0].score >= 90.0

    def test_texto_ajeno_no_devuelve_nada(self, sqlserver: Engine, username: str) -> None:
        assert (
            service.buscar_campo(
                username, "capital de Francia", cod_form=COD_FORM_COMPROBANTES, engine=sqlserver
            )
            == []
        )

    def test_limite_de_sugerencias(self, sqlserver: Engine, username: str) -> None:
        coincidencias = service.buscar_campo(
            username, "comprobante", cod_form=COD_FORM_COMPROBANTES, limite=3, engine=sqlserver
        )

        assert len(coincidencias) <= 3


class TestVocabularioDeCampo:
    """Vocabulario de negocio en la búsqueda de campos (T9.5/D67 → T10.7/D83).

    El caso que lo motivó: **«monto» no aparece en ninguna etiqueta del 1092**, así que la búsqueda
    difusa se quedaba vacía, gastaba 5-6 s en la vía semántica y terminaba en
    `CAMPO_NO_RECONOCIDO`; en un caso real (D67) ese descuido bastó para que el agente **omitiera
    una condición** de la pregunta y respondiera mal.

    Hasta T10.7 esto lo resolvía un mapa en código; ahora lo resuelve el **contexto del
    formulario**, que es lo que carga aquí `vocabulario_de_la_base` desde la base de datos.
    """

    def test_la_difusa_no_lo_encontraba(self, sqlserver: Engine, username: str) -> None:
        """Lo que justifica la red: sin vocabulario, «monto» no encuentra **nada** en el 1092."""
        assert (
            service._campos_por_similitud(
                username, "monto", cod_form=COD_FORM_COMPROBANTES, engine=sqlserver
            )
            == []
        )

    def test_monto_resuelve_al_campo_de_importe(
        self, sqlserver: Engine, username: str, vocabulario_de_la_base: None
    ) -> None:
        candidatos = service.buscar_campo(
            username, "monto", cod_form=COD_FORM_COMPROBANTES, engine=sqlserver
        )

        assert [c.campo.nombre_campo for c in candidatos] == ["IMPORTE", "IMPORTENETO"]

    def test_un_campo_con_la_palabra_gana_al_vocabulario(
        self, sqlserver: Engine, username: str
    ) -> None:
        """Donde el catálogo **sí** usa la palabra, manda la coincidencia literal (1121)."""
        candidatos = service.buscar_campo(
            username, "monto", cod_form=COD_FORM_CHECKLIST, engine=sqlserver
        )

        nombres = [c.campo.nombre_campo for c in candidatos]
        assert any(nombre.startswith("MONTO") for nombre in nombres), nombres


class TestCache:
    """La caché evita repetir consultas costosas (T1.6)."""

    def test_la_segunda_llamada_no_va_a_la_bd(self, sqlserver: Engine, username: str) -> None:
        service.campos_de_formulario(COD_FORM_COMPROBANTES, username, engine=sqlserver)
        tras_primera = service.estadisticas_cache()["misses"]
        service.campos_de_formulario(COD_FORM_COMPROBANTES, username, engine=sqlserver)

        assert service.estadisticas_cache()["misses"] == tras_primera
        assert service.estadisticas_cache()["hits"] >= 1


class TestConsultaDeVariasPalabras:
    """T9.12: el agente junta varios campos en una sola consulta y antes se perdia.

    Medido en T9.11 con los formularios 1116 y 1127 (recien probados): «importe facturado importe
    del comprobante» no devolvia nada, o devolvia un campo equivocado por la via del vocabulario
    (`MONTODEIGV` 92,2 —«Monto de IGV»— o `ADJUNTARCONFORMIDADDELSERVICIO` 90,6), y el agente
    acababa preguntando por un importe que tenia delante. La causa: la cobertura se diluye entre
    las palabras que no estan en la etiqueta y el sinonimo llegaba antes que la palabra literal.
    """

    def test_la_consulta_larga_encuentra_el_importe(self, sqlserver: Engine, username: str) -> None:
        coincidencias = service.buscar_campo(
            username,
            "importe facturado importe del comprobante",
            cod_form=COD_FORM_COMPROBANTES,
            engine=sqlserver,
        )

        assert coincidencias
        assert coincidencias[0].campo.nombre_campo == "IMPORTE"

    def test_aceptados_por_sunat_llega_a_los_campos_de_sunat(
        self, sqlserver: Engine, username: str
    ) -> None:
        nombres = [
            coincidencia.campo.nombre_campo
            for coincidencia in service.buscar_campo(
                username,
                "aceptados por SUNAT",
                cod_form=COD_FORM_COMPROBANTES,
                engine=sqlserver,
            )
        ]

        assert "RESPUESTADEVALIDEZCPESUNAT" in nombres

    def test_una_consulta_sin_sentido_sigue_vacia(self, sqlserver: Engine, username: str) -> None:
        """La red nueva no inventa: si ninguna palabra existe en el formulario, devuelve vacio."""
        encontrados = service.buscar_campo(
            username, "capital de Francia", cod_form=COD_FORM_COMPROBANTES, engine=sqlserver
        )

        assert encontrados == []

    def test_una_palabra_sigue_resolviendose_por_el_vocabulario(
        self, sqlserver: Engine, username: str, vocabulario_de_la_base: None
    ) -> None:
        coincidencias = service.buscar_campo(
            username, "monto", cod_form=COD_FORM_COMPROBANTES, engine=sqlserver
        )

        assert coincidencias[0].campo.nombre_campo == "IMPORTE"
