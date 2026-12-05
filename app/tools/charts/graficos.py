"""Tool `crear_grafico`: barras, líneas y torta a partir de resultados de otras tools (T9.1).

**De dónde salen los datos.** No de una consulta nueva, sino de los resultados que las tools de
datos ya produjeron **en este turno**: el registro guarda cada `data` bajo una referencia
(`r1`, `r2`, …) y el modelo nos pasa esas referencias. Así el gráfico no puede contradecir a la
cifra que el bot acaba de decir, y el modelo no reescribe ni un número (RF-2 y el espíritu de
D66: «el cálculo lo hace el servidor»).

**Qué se produce.** Un **spec Vega-Lite** (una sola fuente de verdad, en el `meta` del artefacto,
para que el front pueda pintarlo interactivo) y su **PNG** ya renderizado, que es el artefacto que
el usuario descarga. Se eligió `vl-convert` y no `matplotlib` precisamente por eso: la imagen es
una representación del spec, no un dibujo aparte que pueda divergir (D86).

**Qué formas se aceptan.** Tres, que son las que producen las tools de datos:

* `{"grupos": [{valor, registros, resultado}, …]}` — `agrupar_registros` (conteo y suma).
* `{"por_estado"|"desglose": {clave: número}}` — `contar_registros_estado`, `contar_checklist`.
* `{"por_seccion": [{seccion, count, total}, …]}` — `contar_checklist` con `por_seccion=true`
  (el reparto de incumplimientos entre secciones del checklist).
* `[{correlativo, valor, …}, …]` con un valor numérico — `extremo_campo_numerico`, listados.

Cualquier otra cosa se rechaza **diciendo cuál usar**, que es la lección de D74/D75/D81: un rechazo
que no dice el camino correcto deja al agente preguntándole al usuario.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Literal

from pydantic import Field

from app.catalog.datatypes import formatear_numero, parse_decimal
from app.tools.base import ArgumentosDeTool, Tool, ToolContext, ToolResult
from app.tools.registry import herramienta

#: Códigos de error de la tool (estables: el agente los interpreta y las pruebas los verifican).
CODIGO_SIN_DATO = "SIN_DATO"
CODIGO_GRAFICO_NO_DISPONIBLE = "GRAFICO_NO_DISPONIBLE"
CODIGO_REFERENCIA_DESCONOCIDA = "REFERENCIA_DESCONOCIDA"

#: Tipos de gráfico admitidos y cómo se llama cada uno al explicarlo.
TIPOS: dict[str, str] = {"barras": "barras", "lineas": "líneas", "torta": "torta"}

#: Traducción al vocabulario del **frontend**: la herramienta habla español (es lo que pide el
#: usuario: «barras», «líneas», «torta») y el cliente recibe el tipo en el idioma de su librería.
TIPOS_FRONTEND: dict[str, str] = {"barras": "bar", "lineas": "line", "torta": "pie"}

#: Categorías mínimas para que un reparto **se preste** a un gráfico (T9.18).
MIN_CATEGORIAS_PARA_DIBUJAR = 2
#: Hasta aquí, un reparto del todo (CUMPLE/NO APLICA/…) se dibuja como **torta**: es una composición
#: y con pocos trozos se lee de un vistazo. A partir de ahí, barras (una torta de diez no se lee).
MAX_CATEGORIAS_TORTA = 5

#: Tope de series por gráfico: con más, la leyenda ocupa más que el gráfico.
MAX_SERIES = 4
#: Tope de categorías por serie. Las listas que producen las tools son rankings, así que se toman
#: las primeras (las mayores) y **se dice** que se recortó.
MAX_CATEGORIAS = 12
#: Tamaño base de la imagen (a escala 2 sale nítida en pantallas retina).
ANCHO = 640
ALTO = 360
#: A partir de esta longitud, las etiquetas de las categorías se giran: es lo que evita que los
#: nombres largos se solapen y el gráfico quede ilegible (medido con las secciones del checklist,
#: que se llaman «GARANTÍAS, SEGUROS Y OBLIGACIONES CONTRACTUALES»).
LARGO_ETIQUETA_SIN_GIRAR = 12
#: Tope de caracteres por etiqueta: más allá se recorta con puntos suspensivos (el nombre completo
#: sigue en el *tooltip* y en la respuesta del bot).
MAX_LARGO_ETIQUETA = 28
#: Paleta **de tonalidad azul** de la casa (D89): tonos derivados del mismo azul, del más oscuro al
#: más claro. La pidió el equipo (los gráficos son de la marca; una paleta multicolor no lo es) y no
#: la elige el modelo: un color no puede ser una entrada de texto. Los cinco tonos centrales son los
#: de la referencia del equipo y los tres intermedios solo rellenan la rampa para que haya un color
#: por categoría hasta ocho; con más, se repiten (el gráfico recorta a doce).
PALETA = (
    "#2f4a6d",
    "#3e5f8a",
    "#5783bc",
    "#6a9cde",
    "#85b1ea",
    "#a0c5f7",
    "#b5d2f9",
    "#cadffb",
)


class ArgsCrearGrafico(ArgumentosDeTool):
    """Qué gráfico, con qué series y con qué títulos."""

    tipo: Literal["barras", "lineas", "torta"]
    series: list[str] = Field(min_length=1, max_length=MAX_SERIES)
    titulo: str | None = None
    eje_categorias: str | None = None
    eje_valores: str | None = None


def _etiqueta_de(datos: Any) -> str:
    """Etiqueta legible del resultado referenciado (para el título y la leyenda)."""
    if isinstance(datos, dict):
        for clave in ("etiqueta", "etiqueta_valor", "campo", "operacion"):
            valor = datos.get(clave)
            if isinstance(valor, str) and valor.strip():
                return valor.strip()
    return ""


def _pares_de_grupos(datos: dict[str, Any]) -> list[tuple[str, Decimal]]:
    """`agrupar_registros`: una categoría por `valor` y la cifra que la representa."""
    pares: list[tuple[str, Decimal]] = []
    for grupo in datos.get("grupos") or []:
        if not isinstance(grupo, dict):
            return []
        categoria = _texto_de(grupo, "valor")
        if not categoria:
            continue
        # Con `campo_valor` la tool devuelve la agregación **ya formateada** (`resultado`); sin él,
        # el número de registros. Se prefiere la primera porque es lo que pidió el usuario.
        numero = parse_decimal(grupo.get("resultado")) if grupo.get("resultado") else None
        if numero is None:
            numero = parse_decimal(grupo.get("registros"))
        if numero is None:
            continue
        pares.append((categoria, numero))
    return pares


def _pares_de_desglose(datos: dict[str, Any]) -> list[tuple[str, Decimal]]:
    """Conteos con desglose (`por_estado`, `desglose`): una categoría por clave."""
    for clave in ("por_estado", "desglose"):
        desglose = datos.get(clave)
        if isinstance(desglose, dict) and desglose:
            pares = [
                (str(nombre).strip(), Decimal(str(numero)))
                for nombre, numero in desglose.items()
                if str(nombre).strip() and isinstance(numero, (int, float))
            ]
            if pares:
                return pares
    return []


def _pares_de_lista(datos: list[Any]) -> list[tuple[str, Decimal]]:
    """Listado de registros con un valor numérico por cada uno (extremos, rankings sueltos).

    Sirve también para `por_seccion` de `contar_checklist`, que es un listado con la misma forma:
    la categoría puede venir como `correlativo`, `categoria` o `seccion`, y la cifra como `valor`,
    `n` o `count`.
    """
    pares: list[tuple[str, Decimal]] = []
    for fila in datos:
        if not isinstance(fila, dict):
            return []
        categoria = _texto_de(fila, "correlativo", "categoria", "seccion")
        numero = parse_decimal(fila.get("valor"))
        if numero is None:
            numero = parse_decimal(fila.get("n"))
        if numero is None:
            numero = parse_decimal(fila.get("count"))
        if not categoria or numero is None:
            return []
        pares.append((categoria, numero))
    return pares


def _texto_de(fila: dict[str, Any], *claves: str) -> str:
    """Primer valor de texto no vacío de esas claves (los nombres varían por tool)."""
    for clave in claves:
        valor = fila.get(clave)
        if isinstance(valor, str) and valor.strip():
            return valor.strip()
    return ""


def _pares(datos: Any) -> list[tuple[str, Decimal]]:
    """Categorías y valores del resultado referenciado, según su forma (o vacío)."""
    if isinstance(datos, dict):
        return (
            _pares_de_grupos(datos)
            or _pares_de_lista(datos.get("por_seccion") or [])
            or _pares_de_desglose(datos)
        )
    if isinstance(datos, list):
        return _pares_de_lista(datos)
    return []


def _recortar(pares: list[tuple[str, Decimal]]) -> tuple[list[tuple[str, Decimal]], bool]:
    """Se queda con las `MAX_CATEGORIAS` mayores y dice si hubo que recortar.

    Los rankings de las tools ya vienen ordenados de mayor a menor; un desglose puede no estarlo,
    así que se ordena antes (el órden del diccionario no significa nada).
    """
    ordenados = sorted(pares, key=lambda par: -par[1])
    return ordenados[:MAX_CATEGORIAS], len(ordenados) > MAX_CATEGORIAS


def _marca(tipo: str, color: str | None = None) -> dict[str, Any]:
    """La marca de Vega-Lite de cada tipo, con el aviso de valores que pide cada uno.

    `color` solo se pasa cuando el spec **no** tiene codificación de color —una sola serie—: sin él,
    Vega-Lite pinta con **su** paleta por defecto (`#4c78a8` y compañía) y el PNG dejaría de ser «de
    la casa» justo en el caso más común, mientras la pantalla sí usaría la rampa (D89). Con varias
    series (y en la torta) el color lo da la codificación, que también usa la rampa.
    """
    if tipo == "lineas":
        marca: dict[str, Any] = {"type": "line", "point": True, "tooltip": True}
    elif tipo == "torta":
        marca = {"type": "arc", "tooltip": True}
    else:
        marca = {"type": "bar", "tooltip": True}
    if color and tipo != "torta":
        marca["color"] = color
    return marca


def _eje_de_categorias(filas: list[dict[str, Any]], tipo: str) -> dict[str, Any]:
    """Eje de categorías legible: gira y recorta las etiquetas cuando no caben.

    El caso que lo obligó a existir: «NO CUMPLE por sección» de un checklist, con secciones que se
    llaman «GARANTÍAS, SEGUROS Y OBLIGACIONES CONTRACTUALES». Con las etiquetas horizontales se
    solapaban unas con otras y el gráfico (que estaba bien) resultaba ilegible.
    """
    largo = max((len(fila["categoria"]) for fila in filas), default=0)
    girar = largo > LARGO_ETIQUETA_SIN_GIRAR or tipo != "barras"
    eje: dict[str, Any] = {
        "labelAngle": -40 if girar else 0,
        "labelLimit": MAX_LARGO_ETIQUETA * 8,
        "labelOverlap": False,
    }
    if girar:
        eje.update({"labelAlign": "right", "labelAnchor": "end", "labelBaseline": "middle"})
    return eje


def construir_spec(
    *,
    tipo: str,
    titulo: str,
    series: list[dict[str, Any]],
    eje_categorias: str | None = None,
    eje_valores: str | None = None,
) -> dict[str, Any]:
    """Spec Vega-Lite del gráfico (una sola fuente de verdad, D86).

    `series` son `{"nombre": …, "pares": [(categoría, valor), …]}`. Con varias series los datos van
    en formato largo y se distinguen por color; con una sola, el color es la categoría (torta) o no
    hace falta (barras y líneas).
    """
    filas: list[dict[str, Any]] = []
    for serie in series:
        for categoria, valor in serie["pares"]:
            fila: dict[str, Any] = {
                "categoria": categoria,
                # `float` porque el spec es JSON: un `Decimal` no lo serializa `json.dumps` (y el
                # spec se guarda en el `meta` del artefacto). El texto ya formateado va aparte, que
                # es lo que se ve en el tooltip.
                "valor": float(valor),
                "valor_texto": formatear_numero(valor),
            }
            if len(series) > 1:
                fila["serie"] = serie["nombre"]
            filas.append(fila)

    etiqueta_categorias = eje_categorias or "Categoría"
    etiqueta_valores = eje_valores or "Valor"
    spec: dict[str, Any] = {
        "$schema": "https://vega.github.io/schema/vega-lite/v5.json",
        "title": {"text": titulo, "fontSize": 15},
        "data": {"values": filas},
        "mark": _marca(tipo, PALETA[0] if len(series) == 1 else None),
        "width": ANCHO,
        "height": ALTO,
        "background": "white",
        "config": {"range": {"category": list(PALETA)}},
    }

    if tipo == "torta":
        # Una torta con varias series no significa nada: se valida antes de llegar aquí.
        spec["encoding"] = {
            "theta": {"field": "valor", "type": "quantitative", "title": etiqueta_valores},
            "color": {
                "field": "categoria",
                "type": "nominal",
                "title": etiqueta_categorias,
                "legend": {"orient": "right"},
            },
            "tooltip": [
                {"field": "categoria", "type": "nominal", "title": etiqueta_categorias},
                {"field": "valor_texto", "type": "nominal", "title": etiqueta_valores},
            ],
        }
        spec["width"] = 480
        return spec

    spec["encoding"] = {
        "x": {
            "field": "categoria",
            "type": "nominal" if tipo == "barras" else "ordinal",
            "title": etiqueta_categorias,
            "axis": _eje_de_categorias(filas, tipo),
        },
        "y": {"field": "valor", "type": "quantitative", "title": etiqueta_valores},
        "tooltip": [
            {"field": "categoria", "type": "nominal", "title": etiqueta_categorias},
            {"field": "valor_texto", "type": "nominal", "title": etiqueta_valores},
        ],
    }
    if len(series) > 1:
        spec["encoding"]["color"] = {
            "field": "serie",
            "type": "nominal",
            "title": "Serie",
        }
        if tipo == "barras":
            spec["encoding"]["xOffset"] = {"field": "serie", "type": "nominal"}
    return spec


def renderizar_png(spec: dict[str, Any]) -> bytes:
    """Convierte el spec en PNG con `vl-convert` (import perezoso: es una dependencia opcional).

    El import va aquí dentro para que el módulo se pueda importar —y el registro construir— en un
    despliegue sin el grupo `chart`: la tool avisa de que no puede dibujar en lugar de romper el
    arranque.
    """
    import vl_convert as vlc

    return bytes(vlc.vegalite_to_png(spec, scale=2))


@herramienta
class CrearGraficoTool(Tool[ArgsCrearGrafico]):
    name = "crear_grafico"
    description = (
        "Genera un **gráfico** (barras, líneas o torta) a partir de resultados que otras "
        "herramientas ya devolvieron en este turno. Pásale en `series` las referencias "
        "`result_ref` de esos resultados (por ejemplo `r3`), nunca las cifras escritas a mano: el "
        "gráfico sale de los mismos datos que ya diste. Encaja con `agrupar_registros` (para un "
        "ranking), `contar_registros_estado` (para un desglose por estado) y `contar_checklist` "
        "—tanto su desglose como su reparto `por_seccion=true`—, y con `extremo_campo_numerico` o "
        "los listados con un valor numérico. **Un desglose ya trae todas sus categorías en UNA "
        "llamada**: usa esa referencia y listo; no vuelvas a pedir el mismo dato una vez por "
        "categoría (serían varias series, y una torta **no** acepta más de una). Con varias series "
        "(`r2`, `r3`) pinta barras agrupadas o varias líneas. "
        "Pon un `titulo` que diga qué se está mirando («NO CUMPLE por sección»). Devuelve una "
        "**imagen** que el usuario ve y puede descargar: dile en tu respuesta que el gráfico ya "
        "está listo."
    )
    args_model = ArgsCrearGrafico
    capability = "chart"
    #: No consulta SQL Server: trabaja con los resultados del turno.
    requires_engine = False

    async def run(self, ctx: ToolContext, args: ArgsCrearGrafico) -> ToolResult:
        if args.tipo == "torta" and len(args.series) > 1:
            return ToolResult.fallo(
                "ARGUMENTO_INVALIDO",
                "Una torta representa **un** reparto: usa una sola serie (`series` con una "
                "referencia) o pide barras agrupadas, que sí comparan varias series.",
            )

        series: list[dict[str, Any]] = []
        recortadas: list[str] = []
        for referencia in args.series:
            datos = ctx.estado.obtener(referencia)
            if datos is None:
                return ToolResult.fallo(
                    CODIGO_REFERENCIA_DESCONOCIDA,
                    f"No tengo ningún resultado con la referencia «{referencia}». Las disponibles "
                    f"en este turno son: {', '.join(sorted(ctx.estado.resultados)) or 'ninguna'}.",
                    suggestions=[
                        "Llama primero a la herramienta de datos (agrupar_registros, "
                        "contar_registros_estado, contar_checklist…) y usa la referencia que "
                        "devuelva en `result_ref`.",
                    ],
                )
            pares = _pares(datos)
            if not pares:
                return ToolResult.fallo(
                    "ARGUMENTO_INVALIDO",
                    f"El resultado «{referencia}» no tiene una forma que se pueda dibujar. Acepta "
                    "un ranking (`agrupar_registros`), un desglose de conteos "
                    "(`contar_registros_estado`, `contar_checklist`) o el reparto por sección del "
                    "checklist (`contar_checklist` con `por_seccion=true`), o una lista con un "
                    "valor numérico por registro (`extremo_campo_numerico`).",
                    suggestions=[
                        "Llama a la herramienta adecuada y usa **su** `result_ref`.",
                    ],
                )
            recortados, hubo_recorte = _recortar(pares)
            if hubo_recorte:
                recortadas.append(referencia)
            series.append({"nombre": _etiqueta_de(datos) or referencia, "pares": recortados})

        if not any(serie["pares"] for serie in series):
            return ToolResult.fallo(
                CODIGO_SIN_DATO, "No hay datos que dibujar: el resultado está vacío."
            )

        titulo = (args.titulo or "").strip() or _titulo_por_defecto(series)
        spec = construir_spec(
            tipo=args.tipo,
            titulo=titulo[:200],
            series=series,
            eje_categorias=args.eje_categorias,
            eje_valores=args.eje_valores,
        )

        if ctx.almacen is None:
            return ToolResult.fallo(
                CODIGO_GRAFICO_NO_DISPONIBLE,
                "No puedo guardar el gráfico en este momento: dime la cifra sin gráfico.",
            )
        try:
            png = renderizar_png(spec)
        except ImportError:
            return ToolResult.fallo(
                CODIGO_GRAFICO_NO_DISPONIBLE,
                "Este servidor no tiene activado el dibujado de gráficos: dime la cifra sin "
                "gráfico.",
            )

        artefacto = await ctx.almacen.guardar(
            png,
            kind="chart",
            mime="image/png",
            titulo=titulo,
            conversacion_id=ctx.conversacion_id,
            meta={"especificacion": spec, "tipo": args.tipo},
        )

        datos = objeto_de_grafico(tipo=args.tipo, titulo=titulo, series=series)
        ranking = "; ".join(
            f"{categoria}: {formatear_numero(valor)}" for categoria, valor in series[0]["pares"][:5]
        )
        texto = (
            f"Gráfico de {TIPOS[args.tipo]} «{titulo}» listo ({len(series)} serie(s)). "
            f"Primeros valores: {ranking}."
        )
        if recortadas:
            texto += (
                f" Solo se dibujan las {MAX_CATEGORIAS} categorías mayores de "
                f"{', '.join(recortadas)} (las demás no caben en el gráfico)."
            )
        return ToolResult.exito(
            datos,
            texto=texto,
            filas=sum(len(serie["pares"]) for serie in series),
            artifacts=[artefacto],
            meta={
                "artefacto_id": artefacto.id,
                "recortado": bool(recortadas),
                "referencias": list(args.series),
            },
        )


def _titulo_por_defecto(series: list[dict[str, Any]]) -> str:
    """Título cuando el modelo no lo da: «Serie1 vs Serie2» o la etiqueta de la única serie."""
    if len(series) == 1:
        return series[0]["nombre"] or "Gráfico"
    return " · ".join(serie["nombre"] or "Serie" for serie in series)


def es_objeto_de_grafico(datos: Any) -> bool:
    """¿Esto **ya es** un gráfico? (lo devuelve `crear_grafico`)."""
    if not isinstance(datos, dict):
        return False
    series = datos.get("series")
    return (
        str(datos.get("tipo") or "") in set(TIPOS_FRONTEND.values())
        and isinstance(series, list)
        and all(isinstance(serie, dict) and "data" in serie for serie in series)
    )


def _titulo_automatico(datos: dict[str, Any]) -> str:
    """Título del gráfico que nadie pidió, sacado de lo que el usuario preguntó."""
    correlativo = str(datos.get("correlativo") or "").strip()
    if datos.get("por_seccion"):
        resultado = str(datos.get("resultado") or "").strip().title()
        titulo = f"{resultado} por sección" if resultado else "Ítems por sección"
    elif datos.get("por_estado"):
        titulo = "Registros por estado"
    elif datos.get("desglose"):
        titulo = "Ítems por resultado"
    else:
        etiqueta = str(datos.get("etiqueta_valor") or datos.get("etiqueta") or "").strip()
        titulo = f"Distribución por {etiqueta}" if etiqueta else "Distribución"
    return f"{titulo} · {correlativo}" if correlativo else titulo


def grafico_del_resultado(datos: Any) -> dict[str, Any] | None:
    """El gráfico que corresponde a un resultado de tool: el que ya viene hecho o el automático.

    Lo llama el **runtime** tras ejecutar cada herramienta (T9.18), no el modelo: así el gráfico
    aparece siempre que la respuesta se preste, sin gastar una iteración ni depender de que el
    modelo se acuerde de pedirlo.

    **Cuándo se dibuja (regla explícita, y probada):** cuando el resultado **es un reparto** y tiene
    **dos o más categorías**. Son tres formas de reparto: un ranking (`agrupar_registros`), la
    distribución por sección (`contar_checklist` con `por_seccion=true`) y el **desglose** de un
    conteo (`desglose`, `por_estado`). De un dato suelto o de un listado de registros no se dibuja.

    El desglose **se incluyó después de medirlo** (2026-10-04): al excluirlo, la petición explícita
    «una torta con el desglose de CUMPLE, NO CUMPLE y NO APLICA» se quedó **sin ningún gráfico**
    cuando el modelo pasó los tres resultados como tres series y la tool los rechazó (con razón: una
    torta es de una serie). El desglose ya trae las tres categorías en **una** llamada, así que
    dibujarlo es exactamente lo que se pedía. La regla anterior era más estrecha que la intención.
    """
    if not isinstance(datos, dict):
        return None
    if es_objeto_de_grafico(datos):
        return dict(datos)

    pares = _pares_de_grupos(datos) or _pares_de_lista(datos.get("por_seccion") or [])
    composicion = not pares
    if composicion:
        pares = _pares_de_desglose(datos)
    if len(pares) < MIN_CATEGORIAS_PARA_DIBUJAR:
        return None

    recortados, _ = _recortar(pares)
    titulo = _titulo_automatico(datos)
    etiqueta = str(datos.get("etiqueta_valor") or datos.get("resultado") or "").strip()
    # Un reparto corto del todo (`CUMPLE`/`NO APLICA`/…) se lee mejor como torta: es una
    # composición. Un ranking siempre en barras, y una composición larga tampoco (diez trozos no se
    # leen).
    tipo = "torta" if composicion and len(recortados) <= MAX_CATEGORIAS_TORTA else "barras"
    return objeto_de_grafico(
        tipo=tipo,
        titulo=titulo,
        series=[{"nombre": etiqueta or "Valor", "pares": recortados}],
    )


def objeto_de_grafico(*, tipo: str, titulo: str, series: list[dict[str, Any]]) -> dict[str, Any]:
    """**Objeto JSON del gráfico**: el contrato que consume el frontend para dibujarlo.

    Es lo que devuelve la herramienta en `data` y lo que viaja al cliente (evento `chart` de la API
    y lista `charts[]` de la respuesta). La forma la fijó el equipo:

    ```json
    {
      "tipo": "bar",
      "titulo": "...",
      "series": [{"titulo": "...", "data": [2, 1], "etiquetas": ["A", "B"]}]
    }
    ```

    `tipo` ∈ `bar` / `pie` / `line` (el vocabulario del cliente, no el del usuario), `data` lleva
    **números** (los formatea quien dibuja, y el modelo no los reescribe) y `etiquetas` son las
    categorías, una por punto. `series` es una lista porque un mismo gráfico puede comparar varias.
    """
    return {
        "tipo": TIPOS_FRONTEND.get(tipo, "bar"),
        "titulo": titulo,
        "series": [
            {
                "titulo": str(serie.get("nombre") or ""),
                "data": [float(valor) for _, valor in serie["pares"]],
                "etiquetas": [categoria for categoria, _ in serie["pares"]],
            }
            for serie in series
        ],
    }
