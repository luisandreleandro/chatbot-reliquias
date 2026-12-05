"""Pruebas unitarias de `crear_grafico` (T9.1): el spec, las formas que acepta y los rechazos.

Lo que se fija aquí es la **decisión**, no la imagen: qué spec se construye para cada tipo, de qué
resultados se puede sacar una serie, qué se recorta y qué se rechaza (con la llamada correcta en el
mensaje, que es la lección de D74/D75/D81). El PNG se prueba una vez de verdad —y se salta si el
servidor no tiene el grupo `chart`— y el resto del camino usa un doble del renderizador.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from app.config import Settings
from app.security.gate import UserContext
from app.tools.base import Artefacto, EstadoDeTurno, ToolContext
from app.tools.charts import graficos
from app.tools.charts.graficos import ArgsCrearGrafico, CrearGraficoTool

pytestmark = [pytest.mark.unit]

#: Resultado con la forma de `agrupar_registros` (conteo): los conteos de NO CUMPLE del 1121.
GRUPOS_POR_CONTEO = {
    "formulario": "Checklist de Cumplimiento",
    "campo": "SECCION",
    "etiqueta": "Sección",
    "grupos": [
        {"valor": "MEDIO AMBIENTE", "registros": 7},
        {"valor": "COMPROMISOS SOCIALES", "registros": 3},
        {"valor": "SSO", "registros": 1},
    ],
    "total_grupos": 3,
}

#: Resultado con la forma de `agrupar_registros` con `campo_valor` (suma, ya formateada).
GRUPOS_POR_SUMA = {
    "campo": "PROVEEDOR",
    "etiqueta": "Proveedor",
    "etiqueta_valor": "Importe",
    "operacion": "SUM",
    "grupos": [
        {"valor": "WARI SERVICE SAC", "resultado": "1,130,487.91", "registros": 12},
        {"valor": "MACONED", "resultado": "133,748.37", "registros": 23},
    ],
}

#: Resultado con la forma de `contar_registros_estado`.
POR_ESTADO = {
    "total": 426,
    "anulados": 1,
    "finalizados": 100,
    "por_estado": {"RECHAZADO": 36, "RECIBIDO": 31},
}

#: Resultado con la forma de `listar_por_campo` / `extremo_campo_numerico`.
LISTA_CON_VALOR = [
    {"correlativo": "COM2000000034", "valor": 200000},
    {"correlativo": "COM2000000005", "valor": 50000},
]

#: Resultado con la forma de `contar_checklist` con `por_seccion=true` (T9.17): es el reparto que
#: responde al ejemplo literal de US-11, «NO CUMPLE por sección».
POR_SECCION = {
    "count": 3,
    "resultado": "NO CUMPLE",
    "total_evaluados": 19,
    "desglose": {"CUMPLE": 14, "NO CUMPLE": 3, "NO APLICA": 2},
    "secciones": 5,
    "por_seccion": [
        {"seccion": "COMPROMISOS SOCIALES", "count": 2, "total": 4},
        {"seccion": "MEDIO AMBIENTE", "count": 1, "total": 1},
        {"seccion": "SEGURIDAD Y SALUD OCUPACIONAL (SSO)", "count": 0, "total": 5},
    ],
}


class AlmacenDePrueba:
    """Doble del almacén de artefactos: guarda los bytes en memoria y devuelve el artefacto."""

    def __init__(self) -> None:
        self.guardados: list[dict[str, Any]] = []

    async def guardar(
        self,
        contenido: bytes,
        *,
        kind: str,
        mime: str,
        titulo: str = "",
        conversacion_id: Any = None,
        meta: dict[str, Any] | None = None,
        ttl_horas: int | None = None,
    ) -> Artefacto:
        self.guardados.append({"contenido": contenido, "meta": meta or {}, "titulo": titulo})
        return Artefacto(
            kind=kind,
            mime=mime,
            titulo=titulo,
            id="11111111-2222-3333-4444-555555555555",
            url="/v1/artifacts/11111111-2222-3333-4444-555555555555",
            meta={"bytes": len(contenido)},
        )


def _ctx(resultados: dict[str, Any] | None = None, *, con_almacen: bool = True) -> ToolContext:
    """Contexto de turno con resultados ya referenciados (lo que haría el registro)."""
    return ToolContext(
        username="usuario@dominio.pe",
        user_context=UserContext(username="usuario@dominio.pe", es_aprobador=False, formularios=()),
        settings=Settings(  # type: ignore[arg-type]
            _env_file=None,  # type: ignore[call-arg]
            JWT_KEY="clave-de-prueba",
        ),
        estado=EstadoDeTurno(resultados=dict(resultados or {})),
        almacen=AlmacenDePrueba() if con_almacen else None,
    )


def _spec(
    tipo: str, datos: Any, *, series: list[str] | None = None, **extra: Any
) -> dict[str, Any]:
    """Spec construido a partir de `_pares`, que es lo que hace la tool."""
    pares = graficos._pares(datos)
    assert pares, "el resultado de prueba tiene que ser dibujable"
    return graficos.construir_spec(
        tipo=tipo,
        titulo="Prueba",
        series=[{"nombre": "serie", "pares": pares}],
        **extra,
    )


# --------------------------------------------------------------------------- formas aceptadas


def test_de_un_ranking_por_conteo() -> None:
    assert graficos._pares(GRUPOS_POR_CONTEO) == [
        ("MEDIO AMBIENTE", 7),
        ("COMPROMISOS SOCIALES", 3),
        ("SSO", 1),
    ]


def test_de_un_ranking_por_suma_usa_la_cifra_formateada() -> None:
    """Con `campo_valor` la tool devuelve la agregación formateada: se parsea, no se re-formatea."""
    assert graficos._pares(GRUPOS_POR_SUMA) == [
        ("WARI SERVICE SAC", Decimal("1130487.91")),
        ("MACONED", Decimal("133748.37")),
    ]


def test_de_un_desglose_de_conteos() -> None:
    assert graficos._pares(POR_ESTADO) == [("RECHAZADO", 36), ("RECIBIDO", 31)]


def test_de_un_reparto_por_seccion() -> None:
    """El caso que no se podía dibujar antes de T9.17: el incumplimiento, sección a sección.

    Las secciones con 0 entran: «ninguna aquí» es lo que el usuario quiere ver en el gráfico.
    """
    assert graficos._pares(POR_SECCION) == [
        ("COMPROMISOS SOCIALES", 2),
        ("MEDIO AMBIENTE", 1),
        ("SEGURIDAD Y SALUD OCUPACIONAL (SSO)", 0),
    ]


def test_de_una_lista_con_valor_por_registro() -> None:
    assert graficos._pares(LISTA_CON_VALOR) == [
        ("COM2000000034", 200000.0),
        ("COM2000000005", 50000.0),
    ]


@pytest.mark.parametrize(
    "datos",
    [
        {"total": 426},  # un conteo suelto no tiene categorías que dibujar
        [{"correlativo": "COM1000000011"}],  # filas sin valor numérico
        "texto",
        42,
    ],
)
def test_una_forma_no_dibujable_no_inventa_series(datos: Any) -> None:
    assert graficos._pares(datos) == []


# ------------------------------------------------------------------- legibilidad del eje


LARGAS = [
    ("COMPROMISOS SOCIALES", Decimal(2)),
    ("GARANTÍAS, SEGUROS Y OBLIGACIONES CONTRACTUALES", Decimal(0)),
]


def test_las_etiquetas_largas_se_giran_para_no_solaparse() -> None:
    """Medido con el gráfico por sección: sin girarlas, los nombres se pisaban y no se leía nada."""
    spec = graficos.construir_spec(
        tipo="barras", titulo="Por sección", series=[{"nombre": "NO CUMPLE", "pares": LARGAS}]
    )

    eje = spec["encoding"]["x"]["axis"]
    assert eje["labelAngle"] < 0
    assert eje["labelAlign"] == "right"
    assert eje["labelOverlap"] is False
    assert eje["labelLimit"] >= 100, "lo que no cabe se recorta con puntos suspensivos"


def test_las_etiquetas_cortas_se_quedan_horizontales() -> None:
    """Girarlas sin necesidad ocupa media imagen: solo se gira cuando hace falta."""
    spec = _spec("barras", POR_ESTADO)

    eje = spec["encoding"]["x"]["axis"]
    assert eje["labelAngle"] == 0
    assert "labelAlign" not in eje


# --------------------------------------------------------------------------- el spec


def test_barras_usa_la_categoria_como_nominal() -> None:
    spec = _spec("barras", GRUPOS_POR_CONTEO)

    assert spec["mark"]["type"] == "bar"
    x = spec["encoding"]["x"]
    assert x["field"] == "categoria"
    assert x["type"] == "nominal"
    assert x["title"] == "Categoría"
    # El eje es dict aparte porque depende del largo de las etiquetas (legibilidad): con
    # «COMPROMISOS SOCIALES» se giran, que es lo que impide que se solapen.
    assert x["axis"]["labelAngle"] < 0
    assert spec["encoding"]["y"]["type"] == "quantitative"
    assert [fila["valor"] for fila in spec["data"]["values"]] == [7, 3, 1]
    assert spec["title"]["text"] == "Prueba"


def test_lineas_usa_la_categoria_como_ordinal_y_puntos() -> None:
    spec = _spec("lineas", GRUPOS_POR_CONTEO)

    assert spec["mark"]["type"] == "line"
    assert spec["mark"]["point"] is True
    assert spec["encoding"]["x"]["type"] == "ordinal"


def test_la_torta_reparte_por_categoria_y_no_tiene_ejes() -> None:
    spec = _spec("torta", GRUPOS_POR_CONTEO)

    assert spec["mark"]["type"] == "arc"
    assert spec["encoding"]["theta"]["field"] == "valor"
    assert spec["encoding"]["color"]["field"] == "categoria"
    assert "x" not in spec["encoding"] and "y" not in spec["encoding"]


def test_una_serie_pinta_con_el_azul_de_la_casa() -> None:
    """Con **una** serie el spec no tiene codificación de color, así que el color se fija a mano.

    Sin esto Vega-Lite pinta con **su** azul por defecto y el PNG descargable saldría de otro color
    que el mismo gráfico en pantalla (D89): lo destapó leer el spec, no una prueba.
    """
    spec = _spec("barras", GRUPOS_POR_CONTEO)

    assert spec["mark"]["color"] == graficos.PALETA[0]
    assert "color" not in spec["encoding"]


def test_varias_series_dejan_el_color_a_la_codificacion() -> None:
    """Con varias series el color lo da la codificación (que usa la misma rampa)."""
    spec = graficos.construir_spec(
        tipo="barras",
        titulo="Comparación",
        series=[
            {"nombre": "enero", "pares": [("A", Decimal(1)), ("B", Decimal(2))]},
            {"nombre": "febrero", "pares": [("A", Decimal(3)), ("B", Decimal(4))]},
        ],
    )

    assert "color" not in spec["mark"]


def test_la_torta_deja_el_color_a_la_codificacion() -> None:
    """En la torta el color es la categoría: fijar la marca pintaría todos los trozos iguales."""
    spec = _spec("torta", GRUPOS_POR_CONTEO)

    assert "color" not in spec["mark"]


def test_varias_series_se_distinguen_por_color() -> None:
    spec = graficos.construir_spec(
        tipo="barras",
        titulo="Comparación",
        series=[
            {"nombre": "enero", "pares": [("A", Decimal(1)), ("B", Decimal(2))]},
            {"nombre": "febrero", "pares": [("A", Decimal(3)), ("B", Decimal(4))]},
        ],
    )

    assert spec["encoding"]["color"]["field"] == "serie"
    assert spec["encoding"]["xOffset"]["field"] == "serie"
    assert {fila["serie"] for fila in spec["data"]["values"]} == {"enero", "febrero"}


def test_los_valores_llevan_su_texto_para_el_tooltip() -> None:
    spec = _spec("barras", GRUPOS_POR_SUMA)

    textos = {fila["categoria"]: fila["valor_texto"] for fila in spec["data"]["values"]}
    assert textos["WARI SERVICE SAC"] == "1,130,487.91"


def test_las_etiquetas_de_los_ejes_se_pueden_fijar() -> None:
    spec = _spec("barras", GRUPOS_POR_CONTEO, eje_categorias="Sección", eje_valores="NO CUMPLE")

    assert spec["encoding"]["x"]["title"] == "Sección"
    assert spec["encoding"]["y"]["title"] == "NO CUMPLE"


def test_la_paleta_es_fija_y_no_viene_del_modelo() -> None:
    """Un color no puede ser una entrada de texto: la paleta es de la casa."""
    spec = _spec("barras", GRUPOS_POR_CONTEO)

    assert spec["config"]["range"]["category"] == list(graficos.PALETA)


def test_la_paleta_es_una_rampa_de_azules() -> None:
    """La pidió el equipo (D89): gráficos de la marca, no un arcoíris.

    Se comprueba lo que se puede comprobar de un color: que **todos** son azules (el canal azul por
    encima del rojo y del verde), que hay tonos distintos y que la rampa va de oscuro a claro. Sin
    esto, cambiar la paleta «para probar» se lleva la identidad visual sin que nadie se entere.
    """
    canales = []
    for color in graficos.PALETA:
        rojo, verde, azul = (int(color[indice : indice + 2], 16) for indice in (1, 3, 5))
        assert azul > rojo and azul > verde, f"{color} no es azul"
        canales.append((rojo, verde, azul))

    assert len(set(graficos.PALETA)) == len(graficos.PALETA), "hay colores repetidos"
    luminancias = [0.2126 * r + 0.7152 * v + 0.0722 * a for r, v, a in canales]
    assert luminancias == sorted(luminancias), "la rampa tiene que ir de oscuro a claro"


def test_se_recortan_las_categorias_de_mas() -> None:
    pares = [(f"categoria-{indice}", Decimal(indice)) for indice in range(30)]

    recortados, hubo = graficos._recortar(pares)

    assert hubo is True
    assert len(recortados) == graficos.MAX_CATEGORIAS
    assert recortados[0][1] == Decimal(29), "se quedan las mayores, no las primeras que llegaron"


# --------------------------------------------------------------------------- la tool


class TestGraficoAutomatico:
    """El gráfico que **nadie pidió**: se dibuja cuando la respuesta se presta (T9.18).

    La regla es determinista y vive en el código, no en el prompt: así el gráfico aparece siempre (y
    sin gastar una iteración del modelo). Aquí se fija **cuándo sí y cuándo no**.
    """

    def test_un_ranking_se_dibuja_solo(self) -> None:
        objeto = graficos.grafico_del_resultado(GRUPOS_POR_CONTEO)

        assert objeto == {
            "tipo": "bar",
            "titulo": "Distribución por Sección",
            "series": [
                {
                    "titulo": "Valor",
                    "data": [7.0, 3.0, 1.0],
                    "etiquetas": ["MEDIO AMBIENTE", "COMPROMISOS SOCIALES", "SSO"],
                }
            ],
        }

    def test_un_ranking_por_suma_usa_la_cifra_agregada_y_su_etiqueta(self) -> None:
        objeto = graficos.grafico_del_resultado(GRUPOS_POR_SUMA)

        assert objeto is not None
        assert objeto["titulo"] == "Distribución por Importe"
        assert objeto["series"][0]["data"] == [1130487.91, 133748.37]

    def test_el_reparto_por_seccion_se_dibuja_con_su_registro_en_el_titulo(self) -> None:
        objeto = graficos.grafico_del_resultado(POR_SECCION)

        assert objeto is not None
        assert objeto["titulo"] == "No Cumple por sección"
        assert objeto["series"][0]["titulo"] == "NO CUMPLE"
        assert objeto["series"][0]["etiquetas"][0] == "COMPROMISOS SOCIALES"

    def test_el_reparto_de_un_conteo_se_dibuja_como_torta(self) -> None:
        """El `desglose` de un conteo **sí** se presta: son las categorías del todo.

        Se incluyó después de medirlo: al excluirlo, «una torta con el desglose de CUMPLE, NO CUMPLE
        y NO APLICA» se quedó sin ningún gráfico cuando el modelo pasó los tres resultados como tres
        series y la torta los rechazó (con razón). El desglose ya trae las tres categorías en una
        llamada: dibujarlo es exactamente lo que se pedía.
        """
        objeto = graficos.grafico_del_resultado(POR_ESTADO)

        assert objeto is not None
        assert objeto["tipo"] == "pie", "un reparto corto del todo se lee como composición"
        assert objeto["titulo"] == "Registros por estado"
        assert objeto["series"][0]["data"] == [36.0, 31.0]

    def test_un_reparto_largo_no_se_dibuja_como_torta(self) -> None:
        """Diez trozos no se leen: a partir de cinco, barras."""
        muchos = {"por_estado": {f"ESTADO {n}": n for n in range(1, 8)}}

        objeto = graficos.grafico_del_resultado(muchos)

        assert objeto is not None and objeto["tipo"] == "bar"

    def test_un_dato_suelto_no_se_dibuja(self) -> None:
        assert graficos.grafico_del_resultado({"count": 36}) is None
        assert graficos.grafico_del_resultado("36") is None
        assert graficos.grafico_del_resultado(None) is None

    def test_un_reparto_de_una_sola_categoria_no_se_dibuja(self) -> None:
        """Una sola categoría no compara nada (y suele ser un ranking truncado por un filtro)."""
        unico = {"grupos": [{"valor": "MACONED", "registros": 23}]}
        solo_uno = {"desglose": {"CUMPLE": 15}}

        assert graficos.grafico_del_resultado(unico) is None
        assert graficos.grafico_del_resultado(solo_uno) is None

    def test_el_grafico_que_ya_tra_hecho_la_tool_se_respeta(self) -> None:
        """Cuando el usuario lo pide, el tipo y el título son los suyos: no se rehace."""
        pedido = {
            "tipo": "pie",
            "titulo": "Comprobantes por estado",
            "series": [
                {"titulo": "Total", "data": [351, 36], "etiquetas": ["CONTABILIZADO", "RECHAZADO"]}
            ],
        }

        assert graficos.es_objeto_de_grafico(pedido) is True
        assert graficos.grafico_del_resultado(pedido) == pedido

    def test_un_listado_de_registros_no_se_dibuja(self) -> None:
        """Un listado son registros, no un reparto: ese gráfico lo pide el usuario."""
        listado = [
            {"correlativo": "COM1000000429", "valor": 1200},
            {"correlativo": "COM1", "valor": 800},
        ]

        assert graficos.grafico_del_resultado(listado) is None

    def test_el_reparto_grande_se_recorta_igual_que_el_pedido(self) -> None:
        """El tope de categorías es el mismo: el gráfico automático no puede ser el que no cabe."""
        muchos = {
            "etiqueta": "Proveedor",
            "grupos": [{"valor": f"p{n}", "registros": n} for n in range(30)],
        }

        objeto = graficos.grafico_del_resultado(muchos)

        assert objeto is not None
        assert len(objeto["series"][0]["data"]) == graficos.MAX_CATEGORIAS
        # Y se quedan las mayores, no las primeras que llegaron.
        assert objeto["series"][0]["data"][0] == 29.0


async def test_genera_el_artefacto_con_el_png_y_el_spec(monkeypatch: pytest.MonkeyPatch) -> None:
    """El artefacto lleva la imagen y, en su `meta`, el spec (fuente de verdad, D86)."""
    monkeypatch.setattr(graficos, "renderizar_png", lambda spec: b"\x89PNG\r\n\x1a\nfake")
    ctx = _ctx({"r1": GRUPOS_POR_CONTEO})

    resultado = await CrearGraficoTool().run(
        ctx, ArgsCrearGrafico(tipo="barras", series=["r1"], titulo="NO CUMPLE por sección")
    )

    assert resultado.ok is True, resultado.error
    artefacto = resultado.artifacts[0]
    assert (artefacto.kind, artefacto.mime) == ("chart", "image/png")
    assert artefacto.url == "/v1/artifacts/11111111-2222-3333-4444-555555555555"
    assert artefacto.titulo == "NO CUMPLE por sección"
    almacen = ctx.almacen
    assert almacen is not None
    assert almacen.guardados[0]["contenido"].startswith(b"\x89PNG")
    assert almacen.guardados[0]["meta"]["especificacion"]["mark"]["type"] == "bar"
    # El `data` es **el objeto que dibuja el frontend** (T9.18): tipo, titulo y series con sus
    # cifras y sus etiquetas. Es lo que viaja al cliente, no una lista de textos formateados.
    assert resultado.data == {
        "tipo": "bar",
        "titulo": "NO CUMPLE por sección",
        "series": [
            {
                "titulo": "Sección",
                "data": [7.0, 3.0, 1.0],
                "etiquetas": ["MEDIO AMBIENTE", "COMPROMISOS SOCIALES", "SSO"],
            }
        ],
    }
    assert resultado.meta["artefacto_id"] == artefacto.id
    assert resultado.meta["recortado"] is False
    assert "MEDIO AMBIENTE: 7" in resultado.texto


async def test_el_titulo_por_defecto_sale_de_la_serie(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(graficos, "renderizar_png", lambda spec: b"\x89PNG")
    ctx = _ctx({"r1": GRUPOS_POR_CONTEO})

    resultado = await CrearGraficoTool().run(ctx, ArgsCrearGrafico(tipo="barras", series=["r1"]))

    assert resultado.data["titulo"] == "Sección"


async def test_avisa_cuando_recorta_categorias(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(graficos, "renderizar_png", lambda spec: b"\x89PNG")
    muchos = {
        "etiqueta": "Sección",
        "grupos": [{"valor": f"s{indice}", "registros": indice} for indice in range(25)],
    }
    ctx = _ctx({"r1": muchos})

    resultado = await CrearGraficoTool().run(
        ctx, ArgsCrearGrafico(tipo="barras", series=["r1"], titulo="Todas")
    )

    assert "Solo se dibujan las 12 categorías mayores" in resultado.texto
    assert len(resultado.data["series"][0]["data"]) == graficos.MAX_CATEGORIAS
    assert resultado.meta["recortado"] is True


async def test_una_referencia_que_no_existe_dice_cuales_hay() -> None:
    ctx = _ctx({"r1": GRUPOS_POR_CONTEO})

    resultado = await CrearGraficoTool().run(ctx, ArgsCrearGrafico(tipo="barras", series=["r9"]))

    assert resultado.ok is False
    assert resultado.error is not None
    assert resultado.error.code == graficos.CODIGO_REFERENCIA_DESCONOCIDA
    assert "r1" in resultado.error.message
    assert resultado.error.suggestions, "un rechazo sin camino de salida deja al agente perdido"


async def test_un_resultado_que_no_se_puede_dibujar_lo_explica() -> None:
    ctx = _ctx({"r1": {"total": 426}})

    resultado = await CrearGraficoTool().run(ctx, ArgsCrearGrafico(tipo="barras", series=["r1"]))

    assert resultado.ok is False
    assert resultado.error is not None
    assert resultado.error.code == "ARGUMENTO_INVALIDO"
    assert "agrupar_registros" in resultado.error.message


async def test_la_torta_admite_una_sola_serie() -> None:
    ctx = _ctx({"r1": GRUPOS_POR_CONTEO, "r2": POR_ESTADO})

    resultado = await CrearGraficoTool().run(
        ctx, ArgsCrearGrafico(tipo="torta", series=["r1", "r2"])
    )

    assert resultado.ok is False
    assert resultado.error is not None
    assert "una sola serie" in resultado.error.message


async def test_sin_almacen_lo_dice_en_vez_de_fallar() -> None:
    ctx = _ctx({"r1": GRUPOS_POR_CONTEO}, con_almacen=False)

    resultado = await CrearGraficoTool().run(ctx, ArgsCrearGrafico(tipo="barras", series=["r1"]))

    assert resultado.ok is False
    assert resultado.error is not None
    assert resultado.error.code == graficos.CODIGO_GRAFICO_NO_DISPONIBLE


async def test_sin_renderizador_lo_dice_en_vez_de_romper(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Un despliegue sin el grupo `chart` avisa; no revienta el turno."""

    def sin_renderizador(spec: dict[str, Any]) -> bytes:
        raise ImportError("No module named 'vl_convert'")

    monkeypatch.setattr(graficos, "renderizar_png", sin_renderizador)
    ctx = _ctx({"r1": GRUPOS_POR_CONTEO})

    resultado = await CrearGraficoTool().run(ctx, ArgsCrearGrafico(tipo="barras", series=["r1"]))

    assert resultado.ok is False
    assert resultado.error is not None
    assert resultado.error.code == graficos.CODIGO_GRAFICO_NO_DISPONIBLE
    assert "sin gráfico" in resultado.error.message


async def test_el_resultado_esta_vacio() -> None:
    vacio = {"etiqueta": "Sección", "grupos": []}
    ctx = _ctx({"r1": vacio})

    resultado = await CrearGraficoTool().run(ctx, ArgsCrearGrafico(tipo="barras", series=["r1"]))

    assert resultado.ok is False
    assert resultado.error is not None
    assert resultado.error.code == "ARGUMENTO_INVALIDO"


# --------------------------------------------------------------------------- el PNG de verdad


def test_el_renderizador_produce_un_png_valido() -> None:
    """Se ejecuta solo con el grupo `chart` instalado (en la imagen de producción lo está)."""
    vl_convert = pytest.importorskip("vl_convert")
    assert vl_convert is not None

    png = graficos.renderizar_png(_spec("barras", GRUPOS_POR_CONTEO))

    assert png.startswith(b"\x89PNG\r\n\x1a\n"), "la firma de PNG es lo que valida el navegador"
    assert len(png) > 1000, "un PNG de un gráfico con datos no puede pesar unos pocos bytes"
