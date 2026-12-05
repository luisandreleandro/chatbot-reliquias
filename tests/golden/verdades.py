"""Verdades recalculadas contra la BD para los casos del golden set.

Cada función devuelve los textos que **deben** aparecer en la respuesta, ya formateados como los
formatea el agente (es-PE), para que la comparación no dependa de que los datos no cambien: el
equipo carga registros y renombra metadatos a diario (ver `08_DECISIONES.md` D39 y el registro de
`06_TAREAS.md`).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from datetime import date
from decimal import Decimal

from sqlalchemy import Engine

from app.catalog.datatypes import formatear_numero, hoy_en_lima, parse_decimal, parse_fecha
from app.catalog.normalize import norm
from app.catalog.service import campos_de_formulario, valores_de_lista_de_campo
from app.db.detalle_repo import (
    FiltroCampo,
    agregar_campo_numerico,
    contar_checklist,
    contar_por_valor_campo,
    contar_por_valor_y_cabecera,
    extremo_numerico,
    obtener_valor_campo,
)
from app.db.formitem_repo import FiltroRegistros, contar_registros, obtener_registro
from app.db.mssql import run_query

FORM_1092 = 1092
FORM_1121 = 1121
RUC_CONTRATISTA = "20513338881"
CORRELATIVO_CHECKLIST = "CHV0000000001"
CORRELATIVO_COMPROBANTE = "COM1000000011"
CAMPO_VENCIMIENTO = "FECHADEVENCIMIENTO"
#: Campo del detalle que identifica a la contratista en el 1092 (lo que `buscar_campo("proveedor")`
#: resuelve).
CAMPO_PROVEEDOR = "PROVEEDOR"
#: Campos del detalle de la pregunta de T9.9 (tres condiciones sobre el mismo comprobante).
CAMPO_VALIDEZ_SUNAT = "RESPUESTADEVALIDEZCPESUNAT"
CAMPO_AFECTO_DETRACCION = "ELCOMPROBANTEQUEESTPRESENTANDO"
CAMPO_PAGO_AUTODETRACCION = "HAREALIZADOELPAGODELAAUTODETRA"
VALIDEZ_ACEPTADO = "ACEPTADO"
DETRACCION_SI = "SI"
PAGO_PENDIENTE = "NO"
AGOSTO_DESDE = date(2026, 8, 1)
AGOSTO_HASTA = date(2026, 8, 31)
JULIO_DESDE = date(2026, 7, 1)
JULIO_HASTA = date(2026, 7, 3)

Verdad = Callable[[Engine, str], list[str]]


def _numeros(valor: Decimal | None) -> str:
    """Formatea un número como lo hace el agente (1,234.50)."""
    return formatear_numero(valor) if valor is not None else "sin dato"


def conteo_ruc_1121(engine: Engine, username: str) -> list[str]:
    """G2/B2: registros de la contratista con ese RUC."""
    total = contar_por_valor_campo(
        FORM_1121, username, "EMPRESACONTRATISTA", RUC_CONTRATISTA, engine=engine
    )
    return [str(total)]


def suma_monto_1121(engine: Engine, username: str) -> list[str]:
    """G12: suma del monto bruto valorizado de esa contratista (agregación filtrada)."""
    resumen = agregar_campo_numerico(
        FORM_1121,
        username,
        "MONTOBRUTOVALORIZADO",
        "SUM",
        filtros=[FiltroCampo(campo="EMPRESACONTRATISTA", valor=RUC_CONTRATISTA)],
        engine=engine,
    )
    return [_numeros(resumen.valor)]


def conteo_noaplica_sso_1121(engine: Engine, username: str) -> list[str]:
    """G6: NO APLICA de la sección SSO del checklist CHV0000000001.

    La sección se localiza **por texto** (SSO / SALUD OCUPACIONAL) porque su nombre ha cambiado
    ya una vez; fijarlo en el test lo dejaría obsoleto en el próximo cambio de metadatos.
    """
    return _conteo_checklist_en_seccion(engine, username, ("sso", "salud ocupacional"), "NO APLICA")


def conteo_noaplica_garantias_1121(engine: Engine, username: str) -> list[str]:
    """G7: NO APLICA de GARANTÍAS, SEGUROS Y OBLIGACIONES CONTRACTUALES."""
    return _conteo_checklist_en_seccion(engine, username, ("garantias", "seguros"), "NO APLICA")


def conteo_cumple_1121(engine: Engine, username: str) -> list[str]:
    """G5: CUMPLE del checklist CHV0000000001."""
    return [_contar(engine, username, None, "CUMPLE")]


#: Registro del checklist con incumplimientos (medido el 2026-10-04: 3 NO CUMPLE, en dos secciones).
#: El caso se pregunta por **ese** registro a propósito: por sección y en todo el formulario, los
#: números serían otros y una respuesta equivocada pasaría por buena.
CHECKLIST_CON_INCUMPLIMIENTOS = "CHV0000000002"

#: Reparto de un resultado del checklist entre las secciones, con **SQL propio** (T9.17). La sección
#: de un ítem es su `Grupo`; el agente no puede usar este SQL, solo su verdad.
REPARTO_DEL_CHECKLIST = """
SELECT Grupo AS seccion, Valor, COUNT(*) AS n
FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
WHERE TipoDato = 'CHECKLIST'
  AND Correlativo = :correlativo
GROUP BY Grupo, Valor
ORDER BY Grupo, Valor
"""


def reparto_de_no_cumple_1121(engine: Engine, username: str) -> list[str]:
    """F12 (T9.17): en qué secciones del checklist está el NO CUMPLE y cuántos hay en cada una.

    Devuelve, por cada sección **con** incumplimientos, su nombre y su cifra: la pregunta pide el
    reparto («en qué secciones y cuántos en cada una»), así que una respuesta correcta tiene que
    decir **dónde** están. Las secciones sin nada que reportar no se exigen (nombrarlas es correcto,
    pero no obligatorio) y el total **tampoco**: medido en la primera pasada, el agente respondió el
    reparto completo sin repetir el total, que es una respuesta correcta y no se le puede exigir de
    más. Si la base cambia y este registro se queda sin incumplimientos, la lista sale vacía: el
    caso hay que volver a elegirlo con un registro que los tenga (ver `07_GOLDEN_SET.md`).
    """
    filas = run_query(
        REPARTO_DEL_CHECKLIST,
        {
            "cod_form": FORM_1121,
            "username": username,
            "correlativo": CHECKLIST_CON_INCUMPLIMIENTOS,
        },
        engine=engine,
    )

    con_dato: dict[str, int] = {}
    for fila in filas:
        if str(fila["Valor"] or "").strip() != "NO CUMPLE":
            continue
        n = int(fila["n"] or 0)
        seccion = str(fila["seccion"] or "").strip()
        if seccion:
            con_dato[seccion] = con_dato.get(seccion, 0) + n

    esperado: list[str] = []
    for seccion, n in sorted(con_dato.items(), key=lambda par: (-par[1], par[0])):
        esperado.extend([seccion, str(n)])
    return esperado


def _conteo_checklist_en_seccion(
    engine: Engine, username: str, claves: tuple[str, ...], resultado: str
) -> list[str]:
    """Cuenta `resultado` en la sección cuyo nombre contenga alguna de las claves."""
    seccion = _seccion_por_claves(engine, username, claves)
    if seccion is None:
        return []
    return [_contar(engine, username, seccion, resultado)]


def _contar(engine: Engine, username: str, seccion: str | None, resultado: str) -> str:
    """Conteo del checklist de CHV0000000001 (del formulario, si `seccion` es None)."""
    resumen = contar_checklist(
        FORM_1121,
        username,
        resultado,
        correlativo=CORRELATIVO_CHECKLIST,
        seccion=seccion,
        engine=engine,
    )
    return str(resumen.coincidencias)


def _seccion_por_claves(engine: Engine, username: str, claves: tuple[str, ...]) -> str | None:
    """Nombre real (el que sea hoy) de la sección que contiene alguna de las claves."""
    grupos = {
        campo.grupo
        for campo in campos_de_formulario(FORM_1121, username, engine=engine)
        if campo.tipo_dato == "CHECKLIST" and campo.grupo
    }
    for grupo in sorted(grupos):
        texto = norm(grupo)
        if any(clave in texto for clave in claves):
            return grupo
    return None


def conteo_rechazados_1092(engine: Engine, username: str) -> list[str]:
    """C3-1/H2: comprobantes en estado RECHAZADO."""
    resumen = contar_registros(
        FORM_1092, username, FiltroRegistros(estado="RECHAZADO"), engine=engine
    )
    return [str(resumen.total)]


def conteo_anulados_1092(engine: Engine, username: str) -> list[str]:
    """H3: registros con la bandera de anulación."""
    resumen = contar_registros(FORM_1092, username, engine=engine)
    return [str(resumen.anulados)]


def conteo_finalizados_1092(engine: Engine, username: str) -> list[str]:
    """H4: registros finalizados."""
    resumen = contar_registros(FORM_1092, username, engine=engine)
    return [str(resumen.finalizados)]


def creador_com1000000011(engine: Engine, username: str) -> list[str]:
    """H5: quién creó el registro."""
    registro = obtener_registro(
        FORM_1092, username=username, correlativo="COM1000000011", engine=engine
    )
    return [registro.usuario_creador] if registro else []


def conteo_julio_1_3_1092(engine: Engine, username: str) -> list[str]:
    """H7: rango inclusivo por día."""
    resumen = contar_registros(
        FORM_1092,
        username,
        FiltroRegistros(desde=JULIO_DESDE, hasta=JULIO_HASTA),
        engine=engine,
    )
    return [str(resumen.total)]


def extremo_rh_usd_1092(engine: Engine, username: str) -> list[str]:
    """C3-2: recibo por honorarios de mayor importe en dólares."""
    extremos = extremo_numerico(
        FORM_1092,
        username,
        "IMPORTE",
        direccion="MAX",
        filtros=[
            FiltroCampo(campo="TIPODECOMPROBANTE", valor="RECIBO POR HONORARIOS"),
            FiltroCampo(campo="TIPODEMONEDA", valor="Dólares americanos (USD)"),
        ],
        engine=engine,
    )
    if not extremos:
        return []
    return [extremos[0].correlativo, _numeros(extremos[0].valor)]


def conteo_agosto_1092(engine: Engine, username: str) -> list[str]:
    """C3-3: registros del mes de agosto (por fecha de registro)."""
    resumen = contar_registros(
        FORM_1092,
        username,
        FiltroRegistros(desde=AGOSTO_DESDE, hasta=AGOSTO_HASTA),
        engine=engine,
    )
    return [str(resumen.total)]


def conteo_agosto_detraccion_1092(engine: Engine, username: str) -> list[str]:
    """C3-4: agosto ∩ afectos a detracción."""
    total = contar_por_valor_y_cabecera(
        FORM_1092,
        username,
        "ELCOMPROBANTEQUEESTPRESENTANDO",
        "SI",
        desde=AGOSTO_DESDE,
        hasta=AGOSTO_HASTA,
        engine=engine,
    )
    return [str(total)]


def conteo_factura_1092(engine: Engine, username: str) -> list[str]:
    """C3-6: comprobantes de tipo FACTURA (valor mostrado, no el código `01`)."""
    total = contar_por_valor_campo(
        FORM_1092, username, "TIPODECOMPROBANTE", "FACTURA", engine=engine
    )
    return [str(total)]


def conteo_autodetraccion_1092(engine: Engine, username: str) -> list[str]:
    """C3-8: registros que pagaron la autodetracción (contando registros, no filas)."""
    total = contar_por_valor_campo(
        FORM_1092, username, "HAREALIZADOELPAGODELAAUTODETRA", "SI", engine=engine
    )
    return [str(total)]


# ------------------------------------------------------------------ fechas (T7.1, D58)

#: Vencimiento de cada registro del 1092, leído **fila a fila**. Es una verdad calculada aparte
#: del camino de la tool (`contar_registros_por_campo` con operador) a propósito: si las dos
#: formas de contar no coincidieran, el golden lo diría (así se encontró que SQL Server interpreta
#: `''` como `1900-01-01` y contaba los registros sin fecha como vencidos).
VENCIMIENTOS_1092 = """
SELECT CodItem, Valor
FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
WHERE NombreCampo = :campo
"""


def _dias_de_vencimiento(engine: Engine, username: str) -> list[date]:
    """Día (en hora de Lima) de vencimiento de cada registro que tiene fecha."""
    filas = run_query(
        VENCIMIENTOS_1092,
        {"cod_form": FORM_1092, "username": username, "campo": CAMPO_VENCIMIENTO},
        engine=engine,
    )
    return [momento.date() for fila in filas if (momento := parse_fecha(fila["Valor"]))]


def _cuenta_de_dias(engine: Engine, username: str, condicion: Callable[[date], bool]) -> list[str]:
    """Cuántos registros cumplen la condición sobre su día de vencimiento."""
    return [str(sum(1 for dia in _dias_de_vencimiento(engine, username) if condicion(dia)))]


def vencidos_antes_de_hoy_1092(engine: Engine, username: str) -> list[str]:
    """E1: comprobantes cuyo vencimiento es **estrictamente anterior** a hoy."""
    hoy = hoy_en_lima()
    return _cuenta_de_dias(engine, username, lambda dia: dia < hoy)


def vencen_despues_de_hoy_1092(engine: Engine, username: str) -> list[str]:
    """E2: comprobantes que vencen **después** de hoy (el otro lado del rango)."""
    hoy = hoy_en_lima()
    return _cuenta_de_dias(engine, username, lambda dia: dia > hoy)


def vencen_en_agosto_1092(engine: Engine, username: str) -> list[str]:
    """E3: comprobantes que vencen en agosto del **año en curso**."""
    anio = hoy_en_lima().year
    return _cuenta_de_dias(engine, username, lambda dia: dia.year == anio and dia.month == 8)


def vencimiento_de_com1000000011(engine: Engine, username: str) -> list[str]:
    """E4/E5: fecha de vencimiento del comprobante, tal como se responde (`dd/MM/yyyy`)."""
    fila = obtener_valor_campo(
        FORM_1092, username, CORRELATIVO_COMPROBANTE, CAMPO_VENCIMIENTO, engine=engine
    )
    return [fila.valor.texto] if fila is not None else [""]


#: Proveedor de cada comprobante RECHAZADO del 1092, leído **fila a fila**. La verdad se cuenta en
#: Python (deduplicando los pares, porque el detalle repite filas en los campos con lista de
#: selección, RF-22) en lugar de usar el mismo `GROUP BY` de la herramienta: es la única forma de
#: que la verdad pueda contradecir a la tool, que es justo lo que hizo falta para encontrar el
#: fallo de D66 (el agente contó a mano y respondió una empresa con 2 donde la primera tenía 5).
RECHAZADOS_CON_PROVEEDOR_1092 = """
SELECT Correlativo, Valor, ValorListaSeleccion
FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
WHERE NombreCampo = :campo
  AND Correlativo IN (
      SELECT Correlativo FROM dbo.UFN_FORMITEM(:cod_form, :username)
      WHERE Estado = 'RECHAZADO'
  )
"""


def _ranking_de_proveedores(engine: Engine, username: str) -> list[tuple[str, int]]:
    """Proveedores con más comprobantes rechazados, de mayor a menor (contado en Python).

    El desempate es **alfabético**, igual que el de la consulta agrupada: sin él, este lado
    dependería del orden en que SQL Server devolviera las filas y el golden sería inestable
    (pasó: con cinco empresas empatadas a 2, el conteo en Python eligió una y el SQL otra).
    """
    filas = run_query(
        RECHAZADOS_CON_PROVEEDOR_1092,
        {"cod_form": FORM_1092, "username": username, "campo": CAMPO_PROVEEDOR},
        engine=engine,
    )
    pares = {
        (
            str(fila["Correlativo"]),
            str(fila["ValorListaSeleccion"] or fila["Valor"] or "").strip(),
        )
        for fila in filas
    }
    conteo = Counter(proveedor for _, proveedor in pares if proveedor)
    return sorted(conteo.items(), key=lambda par: (-par[1], par[0]))


def top_proveedor_rechazado_1092(engine: Engine, username: str) -> list[str]:
    """F6: la contratista con más comprobantes RECHAZADOS, con su número."""
    ranking = _ranking_de_proveedores(engine, username)
    if not ranking:
        return []
    proveedor, cuantos = ranking[0]
    return [proveedor, str(cuantos)]


def top_dos_proveedores_rechazados_1092(engine: Engine, username: str) -> list[str]:
    """F7: los dos primeros puestos del ranking.

    Dos y no tres a propósito: el tercer puesto está **empatado** entre cinco empresas, así que
    exigir un nombre concreto sería exigir un desempate que no es información (la tool desempata
    alfabéticamente para ser determinista, pero cualquiera de las cinco sería correcta).
    """
    return [proveedor for proveedor, _ in _ranking_de_proveedores(engine, username)[:2]]


#: Valores de un campo del detalle, leídos **sin** usar la herramienta de listado (T9.6): la
#: verdad se calcula en Python con el intérprete de fechas, que es lo que le permite contradecir a
#: la tool (el mismo criterio que la verdad del ranking de D66).
VALORES_DE_CAMPO_1092 = """
SELECT Correlativo, Valor, ValorListaSeleccion
FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
WHERE NombreCampo = :campo
"""


def _correlativos_con_fecha_en(
    engine: Engine, username: str, campo: str, *, desde: date, hasta: date
) -> list[str]:
    """Correlativos cuyo campo de fecha cae en el rango, con el día calculado en hora de Lima."""
    filas = run_query(
        VALORES_DE_CAMPO_1092,
        {"cod_form": FORM_1092, "username": username, "campo": campo},
        engine=engine,
    )
    dentro: set[str] = set()
    for fila in filas:
        momento = parse_fecha(fila["Valor"])
        if momento is None:
            continue
        if desde <= hoy_en_lima(momento) <= hasta:
            dentro.add(str(fila["Correlativo"]))
    return sorted(dentro)


#: Valores de **dos campos de un mismo registro** (T9.7). La verdad de las operaciones se calcula
#: aquí, en Python y con `Decimal`, sin usar la herramienta que se está midiendo.
PAR_DE_CAMPOS_1092 = """
SELECT NombreCampo, Valor
FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
WHERE Correlativo = :correlativo AND NombreCampo IN (:campo_a, :campo_b)
"""

#: Comprobante cuya diferencia importe/importe neto preguntó el equipo (T9.7).
CORRELATIVO_CON_DETRACCION = "COM1000000221"
#: Comprobante del caso de contexto (M1): «concepto» → `DESCRIPCIN` (T10.2/D80).
CORRELATIVO_CONCEPTO_1092 = "COM1000000429"
CAMPO_IMPORTE = "IMPORTE"
CAMPO_IMPORTE_NETO = "IMPORTENETO"
CAMPO_EMISION = "FECHADEEMISIN"
CAMPO_MONEDA = "TIPODEMONEDA"
MONEDA_SOLES = "Soles (S/)"


def _par_de_valores(engine: Engine, username: str, campo_a: str, campo_b: str) -> dict[str, str]:
    """Los dos valores crudos pedidos, por nombre de campo (un solo registro)."""
    filas = run_query(
        PAR_DE_CAMPOS_1092,
        {
            "cod_form": FORM_1092,
            "username": username,
            "correlativo": CORRELATIVO_CON_DETRACCION,
            "campo_a": campo_a,
            "campo_b": campo_b,
        },
        engine=engine,
    )
    return {str(fila["NombreCampo"]): str(fila["Valor"] or "") for fila in filas}


def diferencia_importe_neto_1092(engine: Engine, username: str) -> list[str]:
    """F9 (T9.7): la diferencia entre el importe y el importe neto de un comprobante.

    Es exactamente lo que el agente **no podía** responder: leía los dos valores y se negaba a
    restarlos (no calcula), que es correcto pero no contesta la pregunta.
    """
    valores = _par_de_valores(engine, username, CAMPO_IMPORTE, CAMPO_IMPORTE_NETO)
    importe = parse_decimal(valores.get(CAMPO_IMPORTE))
    neto = parse_decimal(valores.get(CAMPO_IMPORTE_NETO))
    if importe is None or neto is None:
        return []
    return [formatear_numero((importe - neto).quantize(Decimal("0.01")))]


def dias_emision_vencimiento_1092(engine: Engine, username: str) -> list[str]:
    """F10 (T9.7): los días entre la emisión y el vencimiento del mismo comprobante."""
    valores = _par_de_valores(engine, username, CAMPO_EMISION, CAMPO_VENCIMIENTO)
    emision = parse_fecha(valores.get(CAMPO_EMISION))
    vencimiento = parse_fecha(valores.get(CAMPO_VENCIMIENTO))
    if emision is None or vencimiento is None:
        return []
    return [str(abs((vencimiento.date() - emision.date()).days))]


#: Importe facturado por proveedor en soles, con SQL propio y pivote por registro (T9.8): la misma
#: cifra no se puede calcular en el agente (no calcula) y el ranking por **conteo** da otro orden.
IMPORTE_POR_PROVEEDOR_SOLES_1092 = """
WITH det AS (
    SELECT CodItem,
           MAX(CASE WHEN NombreCampo = :campo_grupo
                    THEN COALESCE(NULLIF(LTRIM(RTRIM(ValorListaSeleccion)), ''), Valor)
               END) AS proveedor,
           MAX(CASE WHEN NombreCampo = :campo_valor
                    THEN TRY_CAST(Valor AS DECIMAL(18,4)) END) AS importe,
           MAX(CASE WHEN NombreCampo = :campo_moneda
                    THEN COALESCE(NULLIF(LTRIM(RTRIM(ValorListaSeleccion)), ''), Valor)
               END) AS moneda
    FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
    GROUP BY CodItem
)
SELECT TOP 3 proveedor, SUM(importe) AS total, COUNT(importe) AS registros
FROM det
WHERE moneda = :moneda
GROUP BY proveedor
ORDER BY total DESC, proveedor
"""


def top_proveedor_por_importe_soles_1092(engine: Engine, username: str) -> list[str]:
    """F9 (T9.8): el proveedor que más facturó en soles, con su total.

    Es la pregunta que el agente no pudo responder: sabía contar comprobantes por proveedor
    (otro orden) y sumar un proveedor con filtros, pero no **agrupar y sumar** de una vez.
    """
    filas = run_query(
        IMPORTE_POR_PROVEEDOR_SOLES_1092,
        {
            "cod_form": FORM_1092,
            "username": username,
            "campo_grupo": CAMPO_PROVEEDOR,
            "campo_valor": CAMPO_IMPORTE,
            "campo_moneda": CAMPO_MONEDA,
            "moneda": MONEDA_SOLES,
        },
        engine=engine,
    )
    if not filas:
        return []
    return [str(filas[0]["proveedor"]), formatear_numero(Decimal(str(filas[0]["total"])))]


#: Monedas de **un** proveedor, con SQL propio y pivote por registro (T9.14). La pregunta real
#: —«¿cuál es el tipo de moneda más usado por el proveedor X?»— no se podía responder bien: el
#: ranking por conteo **resolvía** los filtros, los **mostraba** en su respuesta y no los aplicaba,
#: así que devolvía las cifras de todo el formulario con el nombre del proveedor delante.
#: La verdad se recalcula aquí, sin usar la herramienta que se mide.
MONEDAS_DE_UN_PROVEEDOR_1092 = """
WITH det AS (
    SELECT CodItem,
           MAX(CASE WHEN NombreCampo = :campo_proveedor
                    THEN COALESCE(NULLIF(LTRIM(RTRIM(ValorListaSeleccion)), ''), Valor)
               END) AS proveedor,
           MAX(CASE WHEN NombreCampo = :campo_moneda
                    THEN COALESCE(NULLIF(LTRIM(RTRIM(ValorListaSeleccion)), ''), Valor)
               END) AS moneda
    FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
    GROUP BY CodItem
)
SELECT moneda AS valor, COUNT(*) AS registros
FROM det
WHERE proveedor = :proveedor
  AND LTRIM(RTRIM(ISNULL(moneda, ''))) COLLATE Latin1_General_CI_AI
      NOT IN ('', 'null', 'none', 'nan', '-')
GROUP BY moneda
ORDER BY registros DESC, moneda
"""

#: Proveedor del caso F11. En el 1092 el campo `PROVEEDOR` guarda el **RUC** en `Valor` y el
#: **nombre** en `ValorListaSeleccion` (D27): la pregunta se hace con el nombre, que es lo que el
#: usuario ve en el formulario.
PROVEEDOR_CONTRATOS_MINEROS = "CONTRATOS MINEROS E INVERSIONES SAC"


def moneda_mas_usada_de_contratos_mineros_1092(engine: Engine, username: str) -> list[str]:
    """F11 (T9.14): la moneda más usada por un proveedor concreto, con su número."""
    filas = run_query(
        MONEDAS_DE_UN_PROVEEDOR_1092,
        {
            "cod_form": FORM_1092,
            "username": username,
            "campo_proveedor": CAMPO_PROVEEDOR,
            "campo_moneda": CAMPO_MONEDA,
            "proveedor": PROVEEDOR_CONTRATOS_MINEROS,
        },
        engine=engine,
    )
    if not filas:
        return []
    return [str(filas[0]["valor"]).strip(), str(filas[0]["registros"])]


#: Intersección de **tres** condiciones del detalle (T9.9), con SQL propio: la pregunta real
#: «¿cuántos comprobantes aceptados por SUNAT que están afectos a detracción tienen pendiente el
#: pago de la autodetracción?». La cifra no sale de combinar los tres conteos sueltos (414, 149 y
#: 148), que es lo que el agente llegó a presentar sin responder la pregunta. El SQL es genérico
#: (formulario y campos por parámetro), así que sirve también para el humo del 1116 y del 1127.
INTERSECCION_TRES_CONDICIONES = """
WITH det AS (
    SELECT CodItem,
           MAX(CASE WHEN NombreCampo = :campo_validez
                    THEN COALESCE(NULLIF(LTRIM(RTRIM(ValorListaSeleccion)), ''), Valor)
               END) AS validez,
           MAX(CASE WHEN NombreCampo = :campo_detraccion
                    THEN COALESCE(NULLIF(LTRIM(RTRIM(ValorListaSeleccion)), ''), Valor)
               END) AS detraccion,
           MAX(CASE WHEN NombreCampo = :campo_pago
                    THEN COALESCE(NULLIF(LTRIM(RTRIM(ValorListaSeleccion)), ''), Valor)
               END) AS pago
    FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
    GROUP BY CodItem
)
SELECT COUNT(*) AS n
FROM det
WHERE validez = :aceptado AND detraccion = :afecto AND pago = :pendiente
"""


def aceptados_con_detraccion_sin_pago_1092(engine: Engine, username: str) -> list[str]:
    """F10 (T9.9): la intersección de tres condiciones del detalle. Devuelve la cifra.

    Es lo que el agente no podía calcular: contó las tres por separado y cerró con la reserva
    honesta, porque sumar o restar conteos no da una intersección.
    """
    filas = run_query(
        INTERSECCION_TRES_CONDICIONES,
        {
            "cod_form": FORM_1092,
            "username": username,
            "campo_validez": CAMPO_VALIDEZ_SUNAT,
            "campo_detraccion": CAMPO_AFECTO_DETRACCION,
            "campo_pago": CAMPO_PAGO_AUTODETRACCION,
            "aceptado": VALIDEZ_ACEPTADO,
            "afecto": DETRACCION_SI,
            "pendiente": PAGO_PENDIENTE,
        },
        engine=engine,
    )
    return [str(int(filas[0]["n"] or 0))] if filas else ["0"]


def vencen_en_octubre_1092(engine: Engine, username: str) -> list[str]:
    """F8 (T9.6): la **lista** de comprobantes que vencen en octubre, con su cifra.

    Es lo que el agente no podía dar: contaba los 6 con `contar_registros_por_campo` y, al no
    existir forma de listarlos, agotaba el turno buscando el valor de cada registro.
    """
    correlativos = _correlativos_con_fecha_en(
        engine,
        username,
        CAMPO_VENCIMIENTO,
        desde=date(2026, 10, 1),
        hasta=date(2026, 10, 31),
    )
    return [str(len(correlativos)), *correlativos]


# ------------------------------------------------------------------ humo 1116 y 1127 (T10.6)

#: El humo de T9.11, ahora **reproducible** (`QUESTIONS_TEST_CHATBOT.md` §2 y §3): los dos
#: formularios que nunca se habían probado —el **1116** (`mochoa@agmr.ca`) y el **1127**, de otra
#: empresa (`vzuniga@hypersystemsac.com`)— con las preguntas que allí fallaron por **vocabulario**
#: y no por motor. Cada verdad se recalcula aquí, con SQL propio o con los repositorios, **sin**
#: usar las herramientas que se están midiendo.
FORM_1116 = 1116
FORM_1127 = 1127
USUARIO_1116 = "mochoa@agmr.ca"
USUARIO_1127 = "vzuniga@hypersystemsac.com"
CORRELATIVO_1116 = "COM2000000040"
CORRELATIVO_1127 = "CMP1000000001"
#: El campo de «afecto a detracción» **se llama distinto en cada formulario** —`LAFACTURAQUE...`
#: en el 1116, `ELCOMPROBANTEQUE...` en el 1092 y el 1127—: es exactamente lo que el humo midió
#: (el motor es genérico; el vocabulario es lo que cambia).
CAMPO_DETRACCION_1116 = "LAFACTURAQUEESTPRESENTANDOESTA"
CAMPO_DETRACCION_1127 = "ELCOMPROBANTEQUEESTPRESENTANDO"
#: Campo que el agente intentó usar en el 1116 y que **no existe** en ningún formulario (humo 2.9).
CAMPO_INEXISTENTE_1116 = "PENDIENTEDEPAGODEAUTODETRACCION"

#: Importe facturado por proveedor, **sin** filtrar moneda (humo 2.3 y 3.4: «muéstrame los 3
#: proveedores con mayor importe facturado»).
TOP_PROVEEDORES_POR_IMPORTE = """
WITH det AS (
    SELECT CodItem,
           MAX(CASE WHEN NombreCampo = :campo_grupo
                    THEN COALESCE(NULLIF(LTRIM(RTRIM(ValorListaSeleccion)), ''), Valor)
               END) AS proveedor,
           MAX(CASE WHEN NombreCampo = :campo_valor
                    THEN TRY_CAST(Valor AS DECIMAL(18,4)) END) AS importe
    FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
    GROUP BY CodItem
)
SELECT TOP 3 proveedor, SUM(importe) AS total, COUNT(importe) AS registros
FROM det
WHERE proveedor IS NOT NULL AND importe IS NOT NULL
GROUP BY proveedor
ORDER BY total DESC, proveedor
"""

#: Los comprobantes de mayor importe del formulario, por registro (humo 2.6).
IMPORTES_POR_REGISTRO = """
WITH det AS (
    SELECT CodItem, Correlativo,
           MAX(CASE WHEN NombreCampo = :campo_valor
                    THEN TRY_CAST(Valor AS DECIMAL(18,4)) END) AS importe
    FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
    GROUP BY CodItem, Correlativo
)
SELECT TOP 3 Correlativo, importe
FROM det
WHERE importe IS NOT NULL
ORDER BY importe DESC, Correlativo
"""

#: Valor **crudo** de un campo de un registro concreto (humo 3.6 y el contexto, M1).
VALOR_DE_CAMPO_DE_UN_REGISTRO = """
SELECT Valor
FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
WHERE Correlativo = :correlativo AND NombreCampo = :campo
"""


def _conteo_de_registros(engine: Engine, cod_form: int, username: str) -> list[str]:
    """Total de registros que ese usuario ve en el formulario (el alcance lo pone el servidor)."""
    return [str(contar_registros(cod_form, username, engine=engine).total)]


def _banderas_de_cabecera(engine: Engine, cod_form: int, username: str) -> list[str]:
    """Anulados y finalizados del formulario, que los cuenta la **cabecera**."""
    resumen = contar_registros(cod_form, username, engine=engine)
    return [str(resumen.anulados), str(resumen.finalizados)]


def _interseccion_detraccion(
    engine: Engine, cod_form: int, username: str, campo_detraccion: str
) -> list[str]:
    """ACEPTADO ∩ afecto a detracción ∩ pago pendiente, con SQL propio (T9.9)."""
    filas = run_query(
        INTERSECCION_TRES_CONDICIONES,
        {
            "cod_form": cod_form,
            "username": username,
            "campo_validez": CAMPO_VALIDEZ_SUNAT,
            "campo_detraccion": campo_detraccion,
            "campo_pago": CAMPO_PAGO_AUTODETRACCION,
            "aceptado": VALIDEZ_ACEPTADO,
            "afecto": DETRACCION_SI,
            "pendiente": PAGO_PENDIENTE,
        },
        engine=engine,
    )
    return [str(int(filas[0]["n"] or 0))] if filas else ["0"]


def _moneda_que_contiene(engine: Engine, cod_form: int, username: str, clave: str) -> str:
    """Valor **mostrado** de la lista de monedas que contiene `clave` («sol», «dolar»…).

    Se busca por texto en vez de fijar el literal: el equipo renombra las listas, y un literal
    obsoleto dejaría la suma en «sin dato» sin que nadie se enterara.
    """
    for valor in valores_de_lista_de_campo(cod_form, username, CAMPO_MONEDA, engine=engine):
        if clave in norm(valor.mostrado):
            return valor.mostrado
    return ""


def _suma_de_importes(
    engine: Engine, cod_form: int, username: str, *, moneda: str | None = None
) -> list[str]:
    """Suma del importe: de todas las monedas o solo de una."""
    filtros = (FiltroCampo(campo=CAMPO_MONEDA, valor=moneda),) if moneda else ()
    resumen = agregar_campo_numerico(
        cod_form, username, CAMPO_IMPORTE, "SUM", filtros=filtros, engine=engine
    )
    return [_numeros(resumen.valor)]


def _top_proveedores_por_importe(engine: Engine, cod_form: int, username: str) -> list[str]:
    """Los tres proveedores con mayor importe facturado: nombre y total, en orden."""
    filas = run_query(
        TOP_PROVEEDORES_POR_IMPORTE,
        {
            "cod_form": cod_form,
            "username": username,
            "campo_grupo": CAMPO_PROVEEDOR,
            "campo_valor": CAMPO_IMPORTE,
        },
        engine=engine,
    )
    esperados: list[str] = []
    for fila in filas:
        esperados.append(str(fila["proveedor"]))
        esperados.append(formatear_numero(Decimal(str(fila["total"]))))
    return esperados


def _top_importes_por_registro(engine: Engine, cod_form: int, username: str) -> list[str]:
    """Los tres comprobantes de mayor importe: correlativo y cifra, en orden."""
    filas = run_query(
        IMPORTES_POR_REGISTRO,
        {"cod_form": cod_form, "username": username, "campo_valor": CAMPO_IMPORTE},
        engine=engine,
    )
    esperados: list[str] = []
    for fila in filas:
        esperados.append(str(fila["Correlativo"]))
        esperados.append(formatear_numero(Decimal(str(fila["importe"]))))
    return esperados


def _conteo_por_campo(
    engine: Engine, cod_form: int, username: str, campo: str, valor: str
) -> list[str]:
    """Cuántos registros tienen ese valor en ese campo (contando registros, no filas)."""
    return [str(contar_por_valor_campo(cod_form, username, campo, valor, engine=engine))]


def _diferencia_de_campos(
    engine: Engine, cod_form: int, username: str, correlativo: str, campo_a: str, campo_b: str
) -> list[str]:
    """Diferencia entre dos campos del mismo registro, restada en Python y con `Decimal`."""
    filas = run_query(
        PAR_DE_CAMPOS_1092,
        {
            "cod_form": cod_form,
            "username": username,
            "correlativo": correlativo,
            "campo_a": campo_a,
            "campo_b": campo_b,
        },
        engine=engine,
    )
    valores = {str(fila["NombreCampo"]): str(fila["Valor"] or "") for fila in filas}
    uno = parse_decimal(valores.get(campo_a))
    dos = parse_decimal(valores.get(campo_b))
    if uno is None or dos is None:
        return []
    return [formatear_numero((uno - dos).quantize(Decimal("0.01")))]


def _valor_de_campo(
    engine: Engine, cod_form: int, username: str, correlativo: str, campo: str
) -> list[str]:
    """Valor crudo de un campo de un registro (el agente lo cita con su etiqueta)."""
    filas = run_query(
        VALOR_DE_CAMPO_DE_UN_REGISTRO,
        {
            "cod_form": cod_form,
            "username": username,
            "correlativo": correlativo,
            "campo": campo,
        },
        engine=engine,
    )
    for fila in filas:
        valor = str(fila["Valor"] or "").strip()
        if valor:
            return [valor]
    return []


# ------------------------------------------------------------------ 1116 (40 registros, no OC)


def conteo_registros_1116(engine: Engine, username: str) -> list[str]:
    """Humo 2.1: cuántos registros ve el usuario en el 1116."""
    return _conteo_de_registros(engine, FORM_1116, USUARIO_1116)


def interseccion_detraccion_1116(engine: Engine, username: str) -> list[str]:
    """Humo 2.2: las tres condiciones, con el campo de detracción de **este** formulario."""
    return _interseccion_detraccion(engine, FORM_1116, USUARIO_1116, CAMPO_DETRACCION_1116)


def top_proveedores_importe_1116(engine: Engine, username: str) -> list[str]:
    """Humo 2.3: los tres proveedores con mayor importe facturado."""
    return _top_proveedores_por_importe(engine, FORM_1116, USUARIO_1116)


def suma_importes_soles_1116(engine: Engine, username: str) -> list[str]:
    """Humo 2.4: suma de los importes en soles (la moneda se resuelve por su valor mostrado)."""
    moneda = _moneda_que_contiene(engine, FORM_1116, USUARIO_1116, "sol")
    return _suma_de_importes(engine, FORM_1116, USUARIO_1116, moneda=moneda or None)


def conteo_detraccion_1116(engine: Engine, username: str) -> list[str]:
    """Humo 2.5: comprobantes afectos a detracción (el campo se llama distinto que en el 1092)."""
    return _conteo_por_campo(engine, FORM_1116, USUARIO_1116, CAMPO_DETRACCION_1116, DETRACCION_SI)


def top_importes_1116(engine: Engine, username: str) -> list[str]:
    """Humo 2.6: los comprobantes de mayor importe, con su correlativo."""
    return _top_importes_por_registro(engine, FORM_1116, USUARIO_1116)


def conteo_factura_1116(engine: Engine, username: str) -> list[str]:
    """Humo 2.7: comprobantes de tipo factura (por el valor **mostrado**)."""
    return _conteo_por_campo(engine, FORM_1116, USUARIO_1116, "TIPODECOMPROBANTE", "FACTURA")


def diferencia_importe_neto_1116(engine: Engine, username: str) -> list[str]:
    """Humo 2.8: diferencia importe/importe neto (aquí hay siete numéricos casi homónimos)."""
    return _diferencia_de_campos(
        engine, FORM_1116, USUARIO_1116, CORRELATIVO_1116, CAMPO_IMPORTE, CAMPO_IMPORTE_NETO
    )


# ------------------------------------------------------------------ 1127 (9 registros, ALPAYANA)


def conteo_registros_1127(engine: Engine, username: str) -> list[str]:
    """Humo 3.1: cuántos registros ve el usuario en el 1127."""
    return _conteo_de_registros(engine, FORM_1127, USUARIO_1127)


def interseccion_detraccion_1127(engine: Engine, username: str) -> list[str]:
    """Humo 3.2: las tres condiciones del detalle en el formulario de la otra empresa."""
    return _interseccion_detraccion(engine, FORM_1127, USUARIO_1127, CAMPO_DETRACCION_1127)


def suma_importes_soles_1127(engine: Engine, username: str) -> list[str]:
    """Humo 3.3: la suma que el agente respondió mal sumando el **IGV** (D76)."""
    moneda = _moneda_que_contiene(engine, FORM_1127, USUARIO_1127, "sol")
    return _suma_de_importes(engine, FORM_1127, USUARIO_1127, moneda=moneda or None)


def top_proveedores_importe_1127(engine: Engine, username: str) -> list[str]:
    """Humo 3.4: los tres proveedores con mayor importe facturado."""
    return _top_proveedores_por_importe(engine, FORM_1127, USUARIO_1127)


def importe_total_1127(engine: Engine, username: str) -> list[str]:
    """Humo 3.5: el importe total de facturación (`IMPORTE`, no `MONTODEIGV` ni `IMPORTENETO`)."""
    return _suma_de_importes(engine, FORM_1127, USUARIO_1127)


def banderas_1127(engine: Engine, username: str) -> list[str]:
    """Humo 3.7: anulados y finalizados, que los cuenta la cabecera de este formulario."""
    return _banderas_de_cabecera(engine, FORM_1127, USUARIO_1127)


def proveedor_1127(engine: Engine, username: str) -> list[str]:
    """Humo 3.6: el proveedor del primer comprobante del formulario de otra empresa."""
    return _valor_de_campo(engine, FORM_1127, USUARIO_1127, CORRELATIVO_1127, CAMPO_PROVEEDOR)


# ------------------------------------------------- contexto de negocio del formulario (M1, T10.7)


def concepto_com1000000429_1092(engine: Engine, username: str) -> list[str]:
    """M1: el **concepto** del comprobante, que en el 1092 el contexto lleva a `DESCRIPCIN`.

    «concepto» no existe como campo ni como palabra del catálogo: la única vía es el término
    cargado en el contexto del formulario (`concepto` → `DESCRIPCIN`, T10.2/D80), así que este
    caso es la medida de aceptación de la Fase 10 de extremo a extremo.
    """
    return _valor_de_campo(engine, FORM_1092, username, CORRELATIVO_CONCEPTO_1092, "DESCRIPCIN")


VERDADES: dict[str, Verdad] = {
    "conteo_ruc_1121": conteo_ruc_1121,
    "suma_monto_1121": suma_monto_1121,
    "conteo_cumple_1121": conteo_cumple_1121,
    "reparto_no_cumple_1121": reparto_de_no_cumple_1121,
    "conteo_noaplica_sso_1121": conteo_noaplica_sso_1121,
    "conteo_noaplica_garantias_1121": conteo_noaplica_garantias_1121,
    "conteo_rechazados_1092": conteo_rechazados_1092,
    "conteo_anulados_1092": conteo_anulados_1092,
    "conteo_finalizados_1092": conteo_finalizados_1092,
    "creador_com1000000011": creador_com1000000011,
    "conteo_julio_1_3_1092": conteo_julio_1_3_1092,
    "extremo_rh_usd_1092": extremo_rh_usd_1092,
    "conteo_agosto_1092": conteo_agosto_1092,
    "conteo_agosto_detraccion_1092": conteo_agosto_detraccion_1092,
    "conteo_factura_1092": conteo_factura_1092,
    "conteo_autodetraccion_1092": conteo_autodetraccion_1092,
    "vencidos_antes_de_hoy_1092": vencidos_antes_de_hoy_1092,
    "vencen_despues_de_hoy_1092": vencen_despues_de_hoy_1092,
    "vencen_en_agosto_1092": vencen_en_agosto_1092,
    "vencimiento_de_com1000000011": vencimiento_de_com1000000011,
    "top_proveedor_rechazado_1092": top_proveedor_rechazado_1092,
    "top_dos_proveedores_rechazados_1092": top_dos_proveedores_rechazados_1092,
    "vencen_en_octubre_1092": vencen_en_octubre_1092,
    "diferencia_importe_neto_1092": diferencia_importe_neto_1092,
    "dias_emision_vencimiento_1092": dias_emision_vencimiento_1092,
    "top_proveedor_por_importe_soles_1092": top_proveedor_por_importe_soles_1092,
    "moneda_mas_usada_de_contratos_mineros_1092": moneda_mas_usada_de_contratos_mineros_1092,
    "aceptados_con_detraccion_sin_pago_1092": aceptados_con_detraccion_sin_pago_1092,
    # humo 1116 / 1127 (T10.6)
    "conteo_registros_1116": conteo_registros_1116,
    "interseccion_detraccion_1116": interseccion_detraccion_1116,
    "top_proveedores_importe_1116": top_proveedores_importe_1116,
    "suma_importes_soles_1116": suma_importes_soles_1116,
    "conteo_detraccion_1116": conteo_detraccion_1116,
    "top_importes_1116": top_importes_1116,
    "conteo_factura_1116": conteo_factura_1116,
    "diferencia_importe_neto_1116": diferencia_importe_neto_1116,
    "conteo_registros_1127": conteo_registros_1127,
    "interseccion_detraccion_1127": interseccion_detraccion_1127,
    "suma_importes_soles_1127": suma_importes_soles_1127,
    "top_proveedores_importe_1127": top_proveedores_importe_1127,
    "importe_total_1127": importe_total_1127,
    "banderas_1127": banderas_1127,
    "proveedor_1127": proveedor_1127,
    # contexto de negocio (M1)
    "concepto_com1000000429_1092": concepto_com1000000429_1092,
}
