"""Pruebas de integración de las tools de datos (T3.2).

Ejercitan el camino completo: argumentos del LLM → registro → resolución contra el catálogo →
SQL parametrizado con el `username` del contexto → texto formateado.

La **verdad** de cada conteo se recalcula con los repositorios (SQL directo) en lugar de fijar
números, porque la BD de pruebas cambia (`docs/07_GOLDEN_SET.md`). Los valores que sí se fijan
son los del golden set que no dependen de datos nuevos (formulario, campo resuelto, formato).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import Engine

from app.catalog.datatypes import formatear_numero, hoy_en_lima, parse_fecha
from app.config import Settings
from app.db.detalle_repo import (
    FiltroCampo,
    contar_por_valor_campo,
    contar_por_valor_y_cabecera,
    extremo_numerico,
    leer_pares_de_campos,
)
from app.db.formitem_repo import FiltroRegistros, contar_registros
from app.db.mssql import run_query
from app.security.gate import UserContext, load_user_context
from app.tools.base import EstadoDeTurno, ToolContext, ToolResult
from app.tools.data.calculos import diferencia
from app.tools.registry import ToolRegistry, construir_registro

pytestmark = [pytest.mark.integration]

COD_FORM_COMPROBANTES = 1092
COD_FORM_CHECKLIST = 1121
USUARIO = "mleandro@hypergis.pe"
CORRELATIVO_CHECKLIST = "CHV0000000001"
#: Comprobante con importe e importe neto distintos, el de la pregunta real de T9.7.
CORRELATIVO_COMPROBANTE = "COM1000000221"

#: Suma del importe de **un** proveedor en una moneda, calculada con SQL propio (verdad de T9.8):
#: el pivote deja una fila por registro, así que el detalle duplicado no infla la cifra.
SUMA_DE_UN_PROVEEDOR_1092 = """
WITH det AS (
    SELECT CodItem,
           MAX(CASE WHEN NombreCampo = 'PROVEEDOR'
                    THEN COALESCE(NULLIF(LTRIM(RTRIM(ValorListaSeleccion)), ''), Valor)
               END) AS proveedor,
           MAX(CASE WHEN NombreCampo = 'IMPORTE'
                    THEN TRY_CAST(Valor AS DECIMAL(18,4)) END) AS importe,
           MAX(CASE WHEN NombreCampo = 'TIPODEMONEDA'
                    THEN COALESCE(NULLIF(LTRIM(RTRIM(ValorListaSeleccion)), ''), Valor)
               END) AS moneda
    FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
    GROUP BY CodItem
)
SELECT SUM(importe) AS total, COUNT(importe) AS registros
FROM det
WHERE proveedor = :proveedor AND moneda = :moneda
"""

#: Verdad de T9.14 con **SQL propio**: cuántos registros de **un** proveedor hay en cada moneda.
#: Nació de una pregunta real que el bot no podía responder bien: el ranking por conteo resolvía
#: los filtros, los mostraba en la respuesta y **no** los aplicaba (devolvía las cifras de todo el
#: formulario). Aquí se recalcula aparte, con el pivote de una fila por registro (D28).
MONEDAS_DE_UN_PROVEEDOR_1092 = """
WITH det AS (
    SELECT CodItem,
           MAX(CASE WHEN NombreCampo = 'PROVEEDOR'
                    THEN COALESCE(NULLIF(LTRIM(RTRIM(ValorListaSeleccion)), ''), Valor)
               END) AS proveedor,
           MAX(CASE WHEN NombreCampo = 'TIPODEMONEDA'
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


def _a_numero(texto: str) -> Decimal:
    """Importe formateado en es-PE («1,130,487.91») al número, para comparar órdenes."""
    return Decimal(texto.replace(",", ""))


#: Verdad del orden del listado (T9.15) con **SQL propio**: la fecha de registro extrema del
#: formulario. Se pide la fecha y no el correlativo porque, con empate, cualquiera de los registros
#: que la comparten es una respuesta correcta.
FECHA_EXTREMA_1092 = {
    "MIN": "SELECT MIN(FechaRegistro) AS extremo FROM dbo.UFN_FORMITEM(:cod_form, :username)",
    "MAX": "SELECT MAX(FechaRegistro) AS extremo FROM dbo.UFN_FORMITEM(:cod_form, :username)",
}


def _fecha_extrema(engine: Engine, username: str, agregacion: str) -> object:
    """`MIN`/`MAX` de la fecha de registro del formulario, calculado sin la herramienta."""
    filas = run_query(
        FECHA_EXTREMA_1092[agregacion],
        {"cod_form": COD_FORM_COMPROBANTES, "username": username},
        engine=engine,
    )
    return filas[0]["extremo"] if filas else None


#: La consulta que ordenaba siempre, tal cual era antes de T9.15: sirve para comprobar que el
#: camino por defecto no cambió al añadir el sentido ascendente.
LISTADO_DESCENDENTE_1092 = """
SELECT TOP (:limite) Correlativo
FROM dbo.UFN_FORMITEM(:cod_form, :username)
ORDER BY FechaRegistro DESC, Correlativo
"""


#: Verdad de T9.9 con **SQL propio** (un pivote de una fila por registro, mecanismo distinto del
#: `EXISTS` de la tool, para que la verdad pueda contradecirla): la respuesta a la pregunta real
#: «¿cuántos comprobantes aceptados por SUNAT que están afectos a detracción tienen pendiente el
#: pago de la autodetracción?».
ACEPTADOS_CON_DETRACCION_SIN_PAGO_1092 = """
WITH det AS (
    SELECT CodItem,
           MAX(CASE WHEN NombreCampo = 'RESPUESTADEVALIDEZCPESUNAT'
                    THEN COALESCE(NULLIF(LTRIM(RTRIM(ValorListaSeleccion)), ''), Valor)
               END) AS validez,
           MAX(CASE WHEN NombreCampo = 'ELCOMPROBANTEQUEESTPRESENTANDO'
                    THEN COALESCE(NULLIF(LTRIM(RTRIM(ValorListaSeleccion)), ''), Valor)
               END) AS detraccion,
           MAX(CASE WHEN NombreCampo = 'HAREALIZADOELPAGODELAAUTODETRA'
                    THEN COALESCE(NULLIF(LTRIM(RTRIM(ValorListaSeleccion)), ''), Valor)
               END) AS pago
    FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
    GROUP BY CodItem
)
SELECT COUNT(*) AS n
FROM det
WHERE validez = 'ACEPTADO' AND detraccion = 'SI' AND pago = 'NO'
"""

#: Verdad de **T9.13** con SQL propio (un pivote de una fila por registro): el mismo caso que
#: falló en uso real —«respuesta de validez CPE SUNAT = ACEPTADO» con el **estado** de cabecera
#: RECHAZADO— para comprobar que el camino correcto (el argumento `estado`, no un filtro) cuenta lo
#: mismo que un pivote calculado aparte.
ACEPTADOS_RECHAZADOS_1092 = """
WITH det AS (
    SELECT CodItem,
           MAX(CASE WHEN NombreCampo = 'RESPUESTADEVALIDEZCPESUNAT'
                    THEN COALESCE(NULLIF(LTRIM(RTRIM(ValorListaSeleccion)), ''), Valor)
               END) AS validez
    FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
    GROUP BY CodItem
),
cab AS (
    SELECT CodItem FROM dbo.UFN_FORMITEM(:cod_form, :username) WHERE Estado = :estado
)
SELECT COUNT(*) AS n
FROM det
WHERE validez = 'ACEPTADO' AND CodItem IN (SELECT CodItem FROM cab)
"""


@pytest.fixture(scope="module")
def usuario(sqlserver: Engine) -> UserContext:
    return load_user_context(USUARIO, engine=sqlserver)


@pytest.fixture(scope="module")
def registro(settings: Settings) -> ToolRegistry:
    return construir_registro(settings)


@pytest.fixture
def ctx(sqlserver: Engine, usuario: UserContext, settings: Settings) -> ToolContext:
    return ToolContext(
        username=USUARIO,
        user_context=usuario,
        settings=settings,
        engine=sqlserver,
        estado=EstadoDeTurno(),
        request_id="test",
    )


async def ejecutar(
    registro: ToolRegistry, ctx: ToolContext, nombre: str, **argumentos: object
) -> ToolResult:
    """Ejecuta una tool por el registro, como hará el runtime."""
    return await registro.ejecutar(nombre, ctx, argumentos)


class TestCatalogo:
    """`listar_formularios` y `buscar_campo`."""

    async def test_lista_los_formularios_del_usuario(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        resultado = await ejecutar(registro, ctx, "listar_formularios")

        assert resultado.ok is True
        assert {f["cod_form"] for f in resultado.data} == {1092, 1121}
        assert "1121" in (resultado.texto or "")

    async def test_buscar_campo_resuelve_la_pregunta_larga(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        """Caso C3 del golden set: la etiqueta es una pregunta, el usuario dice un fragmento."""
        resultado = await ejecutar(
            registro,
            ctx,
            "buscar_campo",
            texto="los comprobantes que están afectos a detracción",
            cod_form=COD_FORM_COMPROBANTES,
        )

        assert resultado.ok is True
        assert resultado.data[0]["nombre_campo"] == "ELCOMPROBANTEQUEESTPRESENTANDO"

    async def test_buscar_campo_traduce_dolares_a_tipo_de_moneda(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        resultado = await ejecutar(
            registro, ctx, "buscar_campo", texto="dólares", cod_form=COD_FORM_COMPROBANTES
        )

        assert resultado.data[0]["nombre_campo"] == "TIPODEMONEDA"
        assert resultado.data[0]["tiene_lista"] is True

    async def test_buscar_campo_no_inventa_campos(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        """Caso N2: "el color del registro" no existe → error con sugerencias, no una invención."""
        resultado = await ejecutar(
            registro,
            ctx,
            "buscar_campo",
            texto="color del registro",
            cod_form=COD_FORM_COMPROBANTES,
        )

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == "CAMPO_NO_RECONOCIDO"


class TestCabecera:
    """Conteos y listados sobre `UFN_FORMITEM`."""

    async def test_conteo_por_estado_cuadra_con_el_repositorio(
        self, registro: ToolRegistry, ctx: ToolContext, sqlserver: Engine
    ) -> None:
        verdad = contar_registros(
            COD_FORM_COMPROBANTES, USUARIO, FiltroRegistros(estado="RECHAZADO"), engine=sqlserver
        )

        resultado = await ejecutar(
            registro,
            ctx,
            "contar_registros_estado",
            cod_form=COD_FORM_COMPROBANTES,
            estado="rechazado",
        )

        assert resultado.ok is True
        assert resultado.data["total"] == verdad.total
        assert resultado.data["anulados"] == verdad.anulados
        assert resultado.data["finalizados"] == verdad.finalizados
        assert "RECHAZADO" in resultado.data["por_estado"]

    async def test_el_conteo_sin_filtros_informa_anulados_y_finalizados(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        """RF-17: nunca se ocultan los anulados."""
        resultado = await ejecutar(
            registro, ctx, "contar_registros_estado", cod_form=COD_FORM_COMPROBANTES
        )

        assert resultado.data["total"] > 0
        assert "anulados" in resultado.texto.lower()
        assert "finalizados" in resultado.texto.lower()

    async def test_estado_de_un_registro(
        self, registro: ToolRegistry, ctx: ToolContext, sqlserver: Engine
    ) -> None:
        correlativo = "COM1000000011"

        resultado = await ejecutar(registro, ctx, "estado_registro", correlativo=correlativo)

        assert resultado.ok is True
        assert resultado.data["correlativo"] == correlativo
        assert resultado.data["formulario"] == "Registro de Comprobantes"
        assert resultado.data["estado"] == "RECHAZADO"
        assert resultado.data["anulado"] is False

    async def test_correlativo_inexistente(self, registro: ToolRegistry, ctx: ToolContext) -> None:
        resultado = await ejecutar(registro, ctx, "estado_registro", correlativo="COM1999999999")

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == "NO_ENCONTRADO"

    async def test_listar_registros_respeta_el_limite_y_avisa_del_total(
        self, registro: ToolRegistry, ctx: ToolContext, sqlserver: Engine
    ) -> None:
        verdad = contar_registros(
            COD_FORM_COMPROBANTES, USUARIO, FiltroRegistros(estado="RECHAZADO"), engine=sqlserver
        )

        resultado = await ejecutar(
            registro,
            ctx,
            "listar_registros",
            cod_form=COD_FORM_COMPROBANTES,
            estado="RECHAZADO",
            limite=5,
        )

        assert resultado.ok is True
        assert len(resultado.data) == min(5, verdad.total)
        assert resultado.meta["total"] == verdad.total
        assert resultado.meta["truncado"] is True

    async def test_el_orden_ascendente_devuelve_el_mas_antiguo(
        self, registro: ToolRegistry, ctx: ToolContext, sqlserver: Engine
    ) -> None:
        """El «primer registro» que el agente pedía con `fecha_asc` (T9.15).

        Medido en un turno real: el esquema le ofrecía `orden`, el modelo lo usaba para «el primer
        registro» y la consulta ordenaba **siempre** descendente, así que contestaba con el
        **último** y nadie lo notaba. Se comparan **fechas** y no correlativos: si varios registros
        comparten la fecha extrema, cualquiera de ellos es una respuesta correcta.
        """
        resultado = await ejecutar(
            registro,
            ctx,
            "listar_registros",
            cod_form=COD_FORM_COMPROBANTES,
            orden="fecha_asc",
            limite=5,
        )

        assert resultado.ok is True, resultado.error
        fechas = [fila["fecha_registro"] for fila in resultado.data]
        assert fechas == sorted(fechas), "en orden ascendente las fechas no pueden bajar"
        assert datetime.fromisoformat(fechas[0]) == _fecha_extrema(sqlserver, ctx.username, "MIN")

    async def test_los_mas_recientes_siguen_siendo_el_defecto(
        self, registro: ToolRegistry, ctx: ToolContext, sqlserver: Engine
    ) -> None:
        """El camino de siempre no cambia al añadir el orden: lo que ya era correcto, sigue."""
        resultado = await ejecutar(
            registro, ctx, "listar_registros", cod_form=COD_FORM_COMPROBANTES, limite=5
        )

        fechas = [fila["fecha_registro"] for fila in resultado.data]
        assert fechas == sorted(fechas, reverse=True)
        assert datetime.fromisoformat(fechas[0]) == _fecha_extrema(sqlserver, ctx.username, "MAX")

    async def test_el_orden_de_siempre_devuelve_la_misma_lista(
        self, registro: ToolRegistry, ctx: ToolContext, sqlserver: Engine
    ) -> None:
        """T9.15 añade el sentido ascendente; el descendente tiene que ser la lista de siempre."""
        esperado = [
            str(fila["Correlativo"])
            for fila in run_query(
                LISTADO_DESCENDENTE_1092,
                {"cod_form": COD_FORM_COMPROBANTES, "username": ctx.username, "limite": 10},
                engine=sqlserver,
            )
        ]

        resultado = await ejecutar(
            registro, ctx, "listar_registros", cod_form=COD_FORM_COMPROBANTES, limite=10
        )

        assert [fila["correlativo"] for fila in resultado.data] == esperado

    async def test_estado_desconocido_devuelve_opciones(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        resultado = await ejecutar(
            registro, ctx, "contar_registros_estado", cod_form=COD_FORM_COMPROBANTES, estado="zzz"
        )

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == "ESTADO_NO_RECONOCIDO"
        assert "RECHAZADO" in resultado.error.suggestions


class TestDetalle:
    """Lecturas y conteos sobre `UFN_FORMITEM_DETALLE`."""

    async def test_monto_bruto_del_checklist(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        """Caso G1 del golden set."""
        resultado = await ejecutar(
            registro,
            ctx,
            "obtener_valor_campo",
            correlativo=CORRELATIVO_CHECKLIST,
            campo="MONTOBRUTOVALORIZADO",
        )

        assert resultado.ok is True
        assert resultado.data["campo"] == "MONTOBRUTOVALORIZADO"
        assert resultado.data["tipo"] == "NUMERIC"
        assert resultado.data["sin_dato"] is False
        assert resultado.data["numerico"] is not None
        # El texto ya viene formateado en es-PE con la moneda del registro (RF-16/RF-18).
        assert "MONTOBRUTOVALORIZADO" in (resultado.texto or "") or "o bruto" in (
            resultado.texto or ""
        )
        assert "," in (resultado.texto or "")

    async def test_conteo_por_valor_de_campo(
        self, registro: ToolRegistry, ctx: ToolContext, sqlserver: Engine
    ) -> None:
        verdad = contar_por_valor_campo(
            COD_FORM_COMPROBANTES,
            USUARIO,
            "TIPODECOMPROBANTE",
            "RECIBO POR HONORARIOS",
            engine=sqlserver,
        )

        resultado = await ejecutar(
            registro,
            ctx,
            "contar_registros",
            cod_form=COD_FORM_COMPROBANTES,
            campo="recibo por honorarios",
            valor="RECIBO POR HONORARIOS",
        )

        assert resultado.ok is True
        assert resultado.data["count"] == verdad
        assert resultado.data["count"] > 0

    async def test_conteo_cruzando_detraccion_y_mes(
        self, registro: ToolRegistry, ctx: ToolContext, sqlserver: Engine
    ) -> None:
        """Caso C3-8 del golden set, con el mes calculado desde la BD (no fijado)."""
        desde, hasta = _mes_anterior(sqlserver)
        verdad = contar_por_valor_y_cabecera(
            COD_FORM_COMPROBANTES,
            USUARIO,
            "ELCOMPROBANTEQUEESTPRESENTANDO",
            "SI",
            desde=desde,
            hasta=hasta,
            engine=sqlserver,
        )

        resultado = await ejecutar(
            registro,
            ctx,
            "contar_registros_por_campo",
            campo="afectos a detracción",
            valor="SI",
            cod_form=COD_FORM_COMPROBANTES,
            desde=str(desde),
            hasta=str(hasta),
        )

        assert resultado.ok is True
        assert resultado.data["count"] == verdad

    async def test_contenido_de_un_registro_deduplicado(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        resultado = await ejecutar(registro, ctx, "contenido_registro", correlativo="COM1000000423")

        assert resultado.ok is True
        campos = [fila["campo"] for fila in resultado.data]
        assert len(campos) == len(set(campos)), "los campos no deben repetirse (RF-22)"
        # RF-20: en un campo con lista se devuelve el código Y el valor mostrado. El valor
        # concreto cambia con los datos de la BD, así que no se fija aquí.
        tipo = {fila["campo"]: fila for fila in resultado.data}["TIPODECOMPROBANTE"]
        assert tipo["valor_mostrado"]
        assert tipo["valor"] != tipo["valor_mostrado"]

    async def test_contenido_filtrado_por_seccion_reduce_los_campos(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        completo = await ejecutar(
            registro, ctx, "contenido_registro", correlativo=CORRELATIVO_CHECKLIST
        )
        seccion = await ejecutar(
            registro,
            ctx,
            "contenido_registro",
            correlativo=CORRELATIVO_CHECKLIST,
            grupo="COMPROMISOS SOCIALES",
        )

        assert seccion.ok is True
        assert seccion.data
        assert len(seccion.data) < len(completo.data)

    async def test_seccion_inexistente_devuelve_las_validas(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        resultado = await ejecutar(
            registro,
            ctx,
            "contenido_registro",
            correlativo=CORRELATIVO_CHECKLIST,
            grupo="seccion que no existe",
        )

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == "SECCION_NO_RECONOCIDA"


class TestComparacionDeFechas:
    """Comparar un campo de **fecha** con `<`, `<=`, `>` o `>=` (petición del equipo, 2026-09-29).

    La verdad se recalcula **en Python** (`parse_fecha` + comparación de fechas) y no con el mismo
    SQL de la tool: si las dos formas de contar no coincidieran, la prueba lo dice.
    """

    CAMPO = "FECHADEVENCIMIENTO"

    def _vencidos_en_python(self, engine: Engine, hoy: date, *, operador: str) -> int:
        """Registros (`CodItem`) cuyo vencimiento cumple el operador, leído fila a fila."""
        filas = run_query(
            "SELECT CodItem, Valor FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username) "
            "WHERE NombreCampo = :campo",
            {
                "cod_form": COD_FORM_COMPROBANTES,
                "username": USUARIO,
                "campo": self.CAMPO,
            },
            engine=engine,
        )
        cumplen: set[object] = set()
        for fila in filas:
            momento = parse_fecha(fila["Valor"])
            if momento is None:  # "sin dato" no es "vencido"
                continue
            dia = momento.date()
            if (
                (operador == "<" and dia < hoy)
                or (operador == "<=" and dia <= hoy)
                or (operador == ">" and dia > hoy)
                or (operador == ">=" and dia >= hoy)
            ):
                cumplen.add(fila["CodItem"])
        return len(cumplen)

    @pytest.mark.parametrize("operador", ["<", "<=", ">", ">="])
    async def test_el_conteo_coincide_con_el_calculo_en_python(
        self, registro: ToolRegistry, ctx: ToolContext, sqlserver: Engine, operador: str
    ) -> None:
        """«¿Cuántos han vencido antes de hoy?» y sus variantes, contra la BD real."""
        hoy = hoy_en_lima()
        verdad = self._vencidos_en_python(sqlserver, hoy, operador=operador)

        resultado = await ejecutar(
            registro,
            ctx,
            "contar_registros_por_campo",
            campo="fecha de vencimiento",
            valor=hoy.isoformat(),
            operador=operador,
            cod_form=COD_FORM_COMPROBANTES,
        )

        assert resultado.ok is True, resultado.error
        assert resultado.data["count"] == verdad
        assert resultado.data["operador"] == operador
        assert resultado.data["fecha_limite"] == hoy.isoformat()

    async def test_hay_vencidos_y_se_distinguen_de_los_que_vencen_hoy(
        self, registro: ToolRegistry, ctx: ToolContext, sqlserver: Engine
    ) -> None:
        """`<` y `<=` deben diferir en los que vencen **hoy**: si no, el borde está mal."""
        hoy = hoy_en_lima()
        estricto = await ejecutar(
            registro,
            ctx,
            "contar_registros_por_campo",
            campo="vencimiento",
            valor=hoy.isoformat(),
            operador="<",
            cod_form=COD_FORM_COMPROBANTES,
        )
        inclusive = await ejecutar(
            registro,
            ctx,
            "contar_registros_por_campo",
            campo="vencimiento",
            valor=hoy.isoformat(),
            operador="<=",
            cod_form=COD_FORM_COMPROBANTES,
        )

        assert estricto.ok is True and inclusive.ok is True
        assert estricto.data["count"] <= inclusive.data["count"]
        vencen_hoy = inclusive.data["count"] - estricto.data["count"]
        assert vencen_hoy >= 0
        assert inclusive.data["count"] == self._vencidos_en_python(sqlserver, hoy, operador="<=")

    async def test_un_rango_sobre_un_campo_que_no_es_fecha_se_rechaza(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        """Un 0 por comparar texto se leería como «no hay ninguno»: mejor un error que lo cuente."""
        resultado = await ejecutar(
            registro,
            ctx,
            "contar_registros_por_campo",
            campo="proveedor",
            valor="20513338881",
            operador="<",
            cod_form=COD_FORM_COMPROBANTES,
        )

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == "ARGUMENTO_INVALIDO"
        assert "TEXT" in resultado.error.message


def _secciones_del_checklist(engine: Engine, username: str, correlativo: str) -> set[str]:
    """Secciones (`Grupo`) con ítems de checklist en un registro, con SQL propio (T9.17).

    Se pide `DISTINCT` y sin `GROUP BY Valor`: es a propósito una consulta distinta de la que usa la
    herramienta, para que comparar no sea comparar la herramienta consigo misma.
    """
    filas = run_query(
        """
SELECT DISTINCT Grupo AS seccion
FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
WHERE TipoDato = 'CHECKLIST'
  AND Correlativo = :correlativo
  AND LTRIM(RTRIM(ISNULL(Grupo, ''))) <> ''
""",
        {"cod_form": COD_FORM_CHECKLIST, "username": username, "correlativo": correlativo},
        engine=engine,
    )
    return {str(fila["seccion"]).strip() for fila in filas}


class TestChecklist:
    """`contar_checklist`."""

    async def test_no_cumple_en_una_seccion(self, registro: ToolRegistry, ctx: ToolContext) -> None:
        """Caso G3 del golden set."""
        resultado = await ejecutar(
            registro,
            ctx,
            "contar_checklist",
            resultado="incumplimientos",
            correlativo=CORRELATIVO_CHECKLIST,
            seccion="compromisos sociales",
            cod_form=COD_FORM_CHECKLIST,
        )

        assert resultado.ok is True
        assert resultado.data["resultado"] == "NO CUMPLE"
        assert resultado.data["total_evaluados"] > 0
        assert set(resultado.data["desglose"]) <= {"CUMPLE", "NO CUMPLE", "NO APLICA"}

    async def test_resultado_no_reconocido(self, registro: ToolRegistry, ctx: ToolContext) -> None:
        resultado = await ejecutar(
            registro,
            ctx,
            "contar_checklist",
            resultado="quizá",
            correlativo=CORRELATIVO_CHECKLIST,
            cod_form=COD_FORM_CHECKLIST,
        )

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == "VALOR_NO_VALIDO"
        assert "CUMPLE" in resultado.error.suggestions

    async def test_el_reparto_por_seccion_cuadra_con_el_conteo_de_cada_seccion(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        """T9.17: lo que antes exigía saber de antemano **cuáles** son las secciones.

        La verdad se recalcula, no se fija: por cada sección que devuelve el reparto se pide el
        conteo **de esa sección** (el camino de siempre, ya verificado) y tiene que salir lo mismo.
        Y la suma del reparto tiene que ser el total del registro, sin dejar ítems por el camino.
        """
        reparto = await ejecutar(
            registro,
            ctx,
            "contar_checklist",
            resultado="NO CUMPLE",
            correlativo=CORRELATIVO_CHECKLIST,
            por_seccion=True,
            cod_form=COD_FORM_CHECKLIST,
        )

        assert reparto.ok is True, reparto.error
        secciones = reparto.data["por_seccion"]
        assert len(secciones) >= 2, "un checklist de este formulario tiene varias secciones"

        for fila in secciones:
            una = await ejecutar(
                registro,
                ctx,
                "contar_checklist",
                resultado="NO CUMPLE",
                correlativo=CORRELATIVO_CHECKLIST,
                seccion=fila["seccion"],
                cod_form=COD_FORM_CHECKLIST,
            )
            assert una.ok is True, una.error
            assert una.data["count"] == fila["count"], fila["seccion"]
            assert una.data["total_evaluados"] == fila["total"], fila["seccion"]

        total = await ejecutar(
            registro,
            ctx,
            "contar_checklist",
            resultado="NO CUMPLE",
            correlativo=CORRELATIVO_CHECKLIST,
            cod_form=COD_FORM_CHECKLIST,
        )
        assert reparto.data["count"] == total.data["count"]
        assert reparto.data["total_evaluados"] == total.data["total_evaluados"]
        assert sum(fila["count"] for fila in secciones) == total.data["count"]
        assert sum(fila["total"] for fila in secciones) == total.data["total_evaluados"]

    async def test_el_reparto_trae_todas_las_secciones_del_registro(
        self, registro: ToolRegistry, ctx: ToolContext, sqlserver: Engine
    ) -> None:
        """Una sección sin incumplimientos es un dato, no un hueco: tiene que venir con 0.

        Las secciones esperadas se calculan **con SQL propio** (¿qué `Grupo` tienen los ítems de
        este registro?), no con la consulta que se está midiendo.
        """
        reparto = await ejecutar(
            registro,
            ctx,
            "contar_checklist",
            resultado="NO CUMPLE",
            correlativo=CORRELATIVO_CHECKLIST,
            por_seccion=True,
            cod_form=COD_FORM_CHECKLIST,
        )

        assert reparto.ok is True, reparto.error
        esperadas = _secciones_del_checklist(sqlserver, ctx.username, CORRELATIVO_CHECKLIST)
        devueltas = {fila["seccion"] for fila in reparto.data["por_seccion"]}

        assert esperadas, "el registro tiene ítems de checklist"
        assert devueltas == esperadas
        assert reparto.data["secciones"] == len(reparto.data["por_seccion"])
        assert sum(fila["total"] for fila in reparto.data["por_seccion"]) > 0

    async def test_el_reparto_sin_registro_cuenta_el_formulario_entero(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        """El alcance lo dice el argumento: sin `correlativo`, todos los registros visibles."""
        del_formulario = await ejecutar(
            registro,
            ctx,
            "contar_checklist",
            resultado="NO CUMPLE",
            por_seccion=True,
            cod_form=COD_FORM_CHECKLIST,
        )
        del_registro = await ejecutar(
            registro,
            ctx,
            "contar_checklist",
            resultado="NO CUMPLE",
            correlativo=CORRELATIVO_CHECKLIST,
            por_seccion=True,
            cod_form=COD_FORM_CHECKLIST,
        )

        assert del_formulario.ok is True and del_registro.ok is True
        assert del_formulario.data["total_evaluados"] >= del_registro.data["total_evaluados"]
        assert del_formulario.data["secciones"] == del_registro.data["secciones"]

    async def test_seccion_y_reparto_a_la_vez_se_rechaza(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        resultado = await ejecutar(
            registro,
            ctx,
            "contar_checklist",
            resultado="NO CUMPLE",
            correlativo=CORRELATIVO_CHECKLIST,
            seccion="compromisos sociales",
            por_seccion=True,
            cod_form=COD_FORM_CHECKLIST,
        )

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == "ARGUMENTO_INVALIDO"


class TestNumericos:
    """Agregaciones y extremos."""

    async def test_agregacion_de_un_campo_numerico(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        resultado = await ejecutar(
            registro,
            ctx,
            "agregar_campo_numerico",
            campo="MONTOBRUTOVALORIZADO",
            operacion="SUM",
            cod_form=COD_FORM_CHECKLIST,
        )

        assert resultado.ok is True
        assert resultado.data["n"] > 0
        assert resultado.data["valor"] is not None
        assert "," in resultado.data["valor_texto"], "los miles se formatean en es-PE"

    async def test_agregacion_de_un_campo_de_texto_se_rechaza(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        resultado = await ejecutar(
            registro,
            ctx,
            "agregar_campo_numerico",
            campo="EMPRESACONTRATISTA",
            operacion="SUM",
            cod_form=COD_FORM_CHECKLIST,
        )

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == "ARGUMENTO_INVALIDO"

    async def test_extremo_con_filtros_por_valor_mostrado(
        self, registro: ToolRegistry, ctx: ToolContext, sqlserver: Engine
    ) -> None:
        """Caso C3-9 del golden set: el recibo por honorarios de mayor importe en dólares."""
        verdad = extremo_numerico(
            COD_FORM_COMPROBANTES,
            USUARIO,
            "IMPORTE",
            direccion="MAX",
            filtros=[
                FiltroCampo(campo="TIPODECOMPROBANTE", valor="RECIBO POR HONORARIOS"),
                FiltroCampo(campo="TIPODEMONEDA", valor="Dólares americanos (USD)"),
            ],
            engine=sqlserver,
        )

        resultado = await ejecutar(
            registro,
            ctx,
            "extremo_campo_numerico",
            campo="importe",
            direccion="MAX",
            cod_form=COD_FORM_COMPROBANTES,
            filtros=[
                {"campo": "tipo de comprobante", "valor": "recibo por honorarios"},
                {"campo": "moneda", "valor": "dólares"},
            ],
        )

        assert resultado.ok is True
        assert resultado.data[0]["correlativo"] == verdad[0].correlativo
        aplicados = resultado.data[0]["filtros_aplicados"]
        assert aplicados["TIPODECOMPROBANTE"] == "RECIBO POR HONORARIOS"
        assert aplicados["TIPODEMONEDA"] == "Dólares americanos (USD)"

    async def test_valor_de_lista_invalido_devuelve_opciones(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        resultado = await ejecutar(
            registro,
            ctx,
            "extremo_campo_numerico",
            campo="importe",
            cod_form=COD_FORM_COMPROBANTES,
            filtros=[{"campo": "moneda", "valor": "pesos mexicanos"}],
        )

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == "VALOR_NO_VALIDO"
        assert resultado.error.suggestions


class TestRegistro:
    """`detalle_registro`."""

    async def test_resumen_con_cabecera_y_checklist(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        resultado = await ejecutar(
            registro, ctx, "detalle_registro", correlativo=CORRELATIVO_CHECKLIST
        )

        assert resultado.ok is True
        assert resultado.data["correlativo"] == CORRELATIVO_CHECKLIST
        assert resultado.data["checklist_total"] == 19
        assert resultado.data["checklist"]["CUMPLE"] == 15

    async def test_sin_checklist_no_consulta_el_checklist(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        """Regresión (golden `H5`): con `incluir_checklist=False` la tool reventaba.

        El agente lo usa cuando solo quiere la cabecera del registro; la variable del resumen se
        quedaba sin asignar y el fallo salía como `ERROR_INTERNO` en vez de responder.
        """
        resultado = await ejecutar(
            registro,
            ctx,
            "detalle_registro",
            correlativo=CORRELATIVO_CHECKLIST,
            incluir_checklist=False,
        )

        assert resultado.ok is True
        assert resultado.data["correlativo"] == CORRELATIVO_CHECKLIST
        assert "checklist" not in resultado.data
        assert resultado.texto, "la cabecera se sigue respondiendo"


class TestAlcanceYContexto:
    """El alcance del turno y el estado de trabajo."""

    async def test_formulario_no_habilitado(self, registro: ToolRegistry, ctx: ToolContext) -> None:
        """El `cod_form` del LLM se valida contra los formularios del usuario."""
        resultado = await ejecutar(registro, ctx, "contar_registros_estado", cod_form=9999)

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == "FORMULARIO_NO_HABILITADO"

    async def test_el_correlativo_fija_el_formulario_y_el_estado_del_turno(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        resultado = await ejecutar(
            registro, ctx, "estado_registro", correlativo=CORRELATIVO_CHECKLIST
        )

        assert resultado.ok is True
        assert ctx.estado.cod_form == COD_FORM_CHECKLIST
        assert ctx.estado.correlativo == CORRELATIVO_CHECKLIST

    async def test_el_estado_del_turno_resuelve_la_elipsis(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        """«¿y en MEDIO AMBIENTE?»: el correlativo del turno anterior ya está fijado."""
        ctx.estado.correlativo = CORRELATIVO_CHECKLIST

        resultado = await ejecutar(
            registro,
            ctx,
            "contar_checklist",
            resultado="NO APLICA",
            correlativo=ctx.estado.correlativo,
            seccion="medio ambiente",
        )

        assert resultado.ok is True
        assert resultado.data["resultado"] == "NO APLICA"

    async def test_sin_formulario_declarado_y_con_varios_habilitados_pide_aclaracion(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        resultado = await ejecutar(registro, ctx, "contar_registros_estado", estado="RECHAZADO")

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == "FORMULARIO_INDETERMINADO"

    def test_todas_las_tools_tienen_descripcion_y_esquema(self, registro: ToolRegistry) -> None:
        # 16 de datos (13 de la Fase 3 + `agrupar_registros` (D66) + `listar_por_campo` (T9.6)
        # + `calcular_entre_campos` (T9.7)) más `recordar`/`olvidar` (Fase 4) y `crear_grafico`
        # (T9.1, capacidad `chart`).
        assert len(registro.todas()) == 19
        for tool in registro.todas():
            assert tool.description, tool.name
            esquema = tool.esquema_openai()["function"]
            assert esquema["parameters"]["additionalProperties"] is False
            assert "username" not in esquema["parameters"]["properties"]

    def test_el_conteo_por_campo_declara_los_filtros_en_el_esquema(
        self, registro: ToolRegistry
    ) -> None:
        """T9.9: el modelo pidió `filtros` y la herramienta lo rechazó por no declararlo.

        Sin el parámetro en el esquema, la pregunta (tres condiciones del detalle a la vez) era
        imposible de contestar, por muy preparado que estuviera el SQL.
        """
        tool = next(t for t in registro.todas() if t.name == "contar_registros_por_campo")
        propiedades = tool.esquema_openai()["function"]["parameters"]["properties"]
        assert "filtros" in propiedades


# --------------------------------------------------------------------- utilidades de la prueba


class TestAgrupacion:
    """`agrupar_registros`: ranking de registros por el valor de un campo (D66).

    Nació de un fallo real: sin ninguna forma de agrupar, el agente respondió «la contratista con
    más comprobantes rechazados» **contando a mano** el valor de 36 registros, y se equivocó (dijo
    una empresa con 2 cuando la primera tenía 5). Aquí se comprueban **invariantes** —orden,
    coherencia con el conteo total, tope, tipos admitidos— y no cifras fijas, porque la base de
    desarrollo cambia; la verdad exacta de una pregunta concreta la vigila el golden set.
    """

    async def test_ordena_de_mayor_a_menor(self, registro: ToolRegistry, ctx: ToolContext) -> None:
        resultado = await ejecutar(
            registro,
            ctx,
            "agrupar_registros",
            cod_form=1092,
            campo="proveedor",
            estado="RECHAZADO",
            limite=10,
        )

        assert resultado.ok is True, resultado.error
        grupos = resultado.data["grupos"]
        assert grupos, "el formulario tiene comprobantes rechazados con proveedor"
        conteos = [grupo["registros"] for grupo in grupos]
        assert conteos == sorted(conteos, reverse=True), "se ordena de mayor a menor"
        assert resultado.data["campo"] == "PROVEEDOR"
        assert resultado.data["etiqueta"]
        assert resultado.data["total_grupos"] == len(grupos)

    async def test_el_primero_no_cambia_con_mas_limite(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        """El primero es el máximo de verdad, no el máximo de la ventana devuelta."""
        corto = await ejecutar(
            registro,
            ctx,
            "agrupar_registros",
            cod_form=1092,
            campo="proveedor",
            estado="RECHAZADO",
            limite=1,
        )
        largo = await ejecutar(
            registro,
            ctx,
            "agrupar_registros",
            cod_form=1092,
            campo="proveedor",
            estado="RECHAZADO",
            limite=10,
        )

        assert corto.data["grupos"][0] == largo.data["grupos"][0]

    async def test_los_grupos_no_superan_el_total(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        """Cada registro cuenta una vez: los grupos no pueden sumar más que el total."""
        total = await ejecutar(
            registro, ctx, "contar_registros_estado", cod_form=1092, estado="RECHAZADO"
        )
        agrupado = await ejecutar(
            registro,
            ctx,
            "agrupar_registros",
            cod_form=1092,
            campo="proveedor",
            estado="RECHAZADO",
            limite=25,
        )

        assert agrupado.data["registros_en_los_grupos"] <= total.data["total"]

    async def test_el_limite_se_respeta_y_lo_dice(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        resultado = await ejecutar(
            registro,
            ctx,
            "agrupar_registros",
            cod_form=1092,
            campo="proveedor",
            estado="RECHAZADO",
            limite=2,
        )

        grupos = resultado.data["grupos"]
        assert len(grupos) <= 2
        if len(grupos) == 2:
            assert "primeros" in (resultado.texto or "")

    async def test_un_campo_numerico_no_se_agrupa(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        """En números casi todos los valores son distintos: no hay ranking que valga."""
        resultado = await ejecutar(
            registro, ctx, "agrupar_registros", cod_form=1092, campo="importe"
        )

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == "ARGUMENTO_INVALIDO"
        assert "NUMERIC" in resultado.error.message

    async def test_sin_registros_en_el_filtro_devuelve_vacio(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        futuro = (date.today() + timedelta(days=365)).isoformat()
        resultado = await ejecutar(
            registro, ctx, "agrupar_registros", cod_form=1092, campo="proveedor", desde=futuro
        )

        assert resultado.ok is True
        assert resultado.data["grupos"] == []
        assert resultado.meta["rows"] == 0

    async def test_los_filtros_acotan_el_ranking(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        """El ranking por conteo **con** un filtro de otro campo (T9.14).

        Nació de una pregunta real —«¿cuál es el tipo de moneda más usado por el proveedor X?»— que
        el bot no podía responder: la herramienta resolvía y **mostraba** los filtros, pero contaba
        sin ellos y devolvía el ranking de **todo** el formulario con el nombre del proveedor
        delante (2 comprobantes del proveedor respondidos con las cifras de los 426).

        La verdad se recalcula con SQL propio (pivote de una fila por registro), no con la
        herramienta que se mide.
        """
        ranking = await ejecutar(
            registro, ctx, "agrupar_registros", cod_form=1092, campo="proveedor", limite=1
        )
        proveedor = ranking.data["grupos"][0]["valor"]

        resultado = await ejecutar(
            registro,
            ctx,
            "agrupar_registros",
            cod_form=1092,
            campo="tipo de moneda",
            filtros=[{"campo": "proveedor", "valor": proveedor}],
            limite=25,
        )

        assert resultado.ok is True, resultado.error
        grupos = resultado.data["grupos"]
        assert grupos, "el proveedor con más comprobantes tiene moneda"

        filas = run_query(
            MONEDAS_DE_UN_PROVEEDOR_1092,
            {"cod_form": 1092, "username": ctx.username, "proveedor": proveedor},
            engine=ctx.engine,
        )
        esperado = {str(fila["valor"]).strip(): int(fila["registros"]) for fila in filas}

        assert {grupo["valor"]: grupo["registros"] for grupo in grupos} == esperado
        assert proveedor in (resultado.texto or ""), "la respuesta dice con qué filtro se hizo"


class TestAgrupacionConSuma:
    """`agrupar_registros` con `campo_valor`: el ranking por la **suma** (T9.8).

    Nació de otra pregunta real: «muéstrame los 5 proveedores con mayor importe facturado en soles».
    El agente solo sabía contar por grupo —que da **otro orden**: el primero por número de
    comprobantes era el quinto por importe— o sumar sin agrupar, así que se quedó sin turno.

    La verdad se calcula aquí con SQL propio (pivote + `SUM`), no con la herramienta que se mide.
    """

    async def test_el_primero_coincide_con_la_suma_calculada_aparte(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        resultado = await ejecutar(
            registro,
            ctx,
            "agrupar_registros",
            cod_form=1092,
            campo="proveedor",
            campo_valor="importe",
            operacion="SUM",
            filtros=[{"campo": "moneda", "valor": "soles"}],
            limite=3,
        )

        assert resultado.ok is True, resultado.error
        grupos = resultado.data["grupos"]
        assert grupos, "el formulario tiene importes en soles"
        primero = grupos[0]
        # La verdad: la suma de ese mismo proveedor, calculada con SQL propio. Si el pivote
        # contara dos veces una fila duplicada del detalle, aquí se vería la diferencia.
        filas = run_query(
            SUMA_DE_UN_PROVEEDOR_1092,
            {
                "cod_form": 1092,
                "username": ctx.username,
                "proveedor": primero["valor"],
                "moneda": "Soles (S/)",
            },
            engine=ctx.engine,
        )
        esperado = formatear_numero(Decimal(str(filas[0]["total"])))

        assert primero["resultado"] == esperado
        assert primero["registros"] > 0

    async def test_ordena_de_mayor_a_menor_y_formatea(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        resultado = await ejecutar(
            registro,
            ctx,
            "agrupar_registros",
            cod_form=1092,
            campo="proveedor",
            campo_valor="importe",
            filtros=[{"campo": "moneda", "valor": "soles"}],
            limite=5,
        )

        assert resultado.ok is True, resultado.error
        resultados = [grupo["resultado"] for grupo in resultado.data["grupos"]]
        assert resultados == sorted(resultados, key=lambda texto: -_a_numero(texto))
        assert all(isinstance(texto, str) for texto in resultados)

    async def test_agrupar_por_un_campo_numerico_sigue_siendo_un_error(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        resultado = await ejecutar(
            registro,
            ctx,
            "agrupar_registros",
            cod_form=1092,
            campo="importe",
            campo_valor="importe",
        )

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == "ARGUMENTO_INVALIDO"
        assert "campo_valor" in resultado.error.message

    async def test_solo_se_agrega_un_campo_numerico(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        resultado = await ejecutar(
            registro,
            ctx,
            "agrupar_registros",
            cod_form=1092,
            campo="proveedor",
            campo_valor="tipo de comprobante",
        )

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == "ARGUMENTO_INVALIDO"
        assert "NUMERIC" in resultado.error.message


class TestListadoPorCampo:
    """`listar_por_campo`: la lista que faltaba (T9.6).

    Nació de una pregunta real —«¿cuáles son los comprobantes que tienen fecha de vencimiento en
    octubre?»—: el agente sabía **contar** los 6 con `contar_registros_por_campo`, pero no había
    forma de obtener **cuáles**, así que fue pidiendo el valor de registro en registro hasta agotar
    el turno y acabó con la reserva honesta («no he podido cerrar la consulta»).

    Se comprueban **invariantes** (coherencia con el conteo, orden, tope, deduplicación) y no
    cifras fijas, porque la base de desarrollo cambia; la verdad exacta la vigila el golden set.
    """

    async def test_cruza_un_campo_del_detalle_con_el_mes_de_registro(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        """Lo que el bot creía imposible («no admite cruzar»): sí se puede, y aquí se comprueba."""
        argumentos = {
            "cod_form": 1092,
            "campo": "afectos a detracción",
            "valor": "SI",
            "desde": "2026-08-01",
            "hasta": "2026-08-31",
        }
        listado = await ejecutar(registro, ctx, "listar_por_campo", **argumentos)
        conteo = await ejecutar(registro, ctx, "contar_registros_por_campo", **argumentos)

        assert listado.ok is True, listado.error
        assert listado.data["total"] == conteo.data["count"]

    async def test_la_lista_coincide_con_el_conteo_y_no_repite(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        """Lista y conteo comparten filtro: si discreparan, uno de los dos mentiría."""
        argumentos = {
            "cod_form": 1092,
            "campo": "fecha de vencimiento",
            "valor_desde": "2026-01-01",
            "valor_hasta": "2026-12-31",
        }
        listado = await ejecutar(registro, ctx, "listar_por_campo", **argumentos)
        conteo = await ejecutar(registro, ctx, "contar_registros_por_campo", **argumentos)

        assert listado.ok is True, listado.error
        correlativos = [fila["correlativo"] for fila in listado.data["registros"]]
        assert listado.data["total"] == conteo.data["count"]
        assert correlativos == sorted(correlativos)
        assert len(correlativos) == len(set(correlativos))
        assert all(fila["valor"] for fila in listado.data["registros"])

    async def test_el_limite_se_respeta_y_lo_dice(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        resultado = await ejecutar(
            registro,
            ctx,
            "listar_por_campo",
            cod_form=1092,
            campo="fecha de vencimiento",
            valor_desde="2026-01-01",
            valor_hasta="2026-12-31",
            limite=2,
        )

        assert resultado.ok is True
        assert len(resultado.data["registros"]) <= 2
        if resultado.data["total"] > 2:
            assert "primeros" in (resultado.texto or "")

    async def test_un_intervalo_en_un_campo_de_texto_lo_guia_a_la_llamada_correcta(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        """El caso que se cazó en el golden (C3-4): el rechazo debe **decir qué hacer**.

        Medido: un mensaje que solo explicaba el error hizo que el agente concluyera «esta consulta
        no es posible» y se rindiera, teniendo la forma correcta a una llamada de distancia.
        """
        resultado = await ejecutar(
            registro,
            ctx,
            "listar_por_campo",
            cod_form=1092,
            campo="afectos a detracción",
            valor="SI",
            valor_desde="2026-08-01",
            valor_hasta="2026-08-31",
        )

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == "ARGUMENTO_INVALIDO"
        sugerencias = " ".join(resultado.error.suggestions or []) + resultado.error.message
        assert "desde" in sugerencias and "hasta" in sugerencias

    async def test_sin_coincidencias_devuelve_lista_vacia(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        futuro = (date.today() + timedelta(days=365)).isoformat()
        resultado = await ejecutar(
            registro,
            ctx,
            "listar_por_campo",
            cod_form=1092,
            campo="fecha de vencimiento",
            valor_desde=futuro,
        )

        assert resultado.ok is True
        assert resultado.data["registros"] == []
        assert resultado.data["total"] == 0


class TestCalcularEntreCampos:
    """`calcular_entre_campos`: operaciones con dos campos (T9.7).

    Nació de otra pregunta real: «¿cuál es la diferencia entre el importe y el importe neto de
    COM1000000221?». El agente leía los dos valores y, con razón, se negaba a restarlos (no
    calcula); la respuesta era correcta y la pregunta quedaba sin contestar durante cuatro
    intentos seguidos.

    Las verdades se calculan **aquí**, leyendo el detalle con SQL propio y operando con `Decimal`:
    si la tool formateara mal o redondeara distinto, la prueba lo vería.
    """

    async def test_la_resta_coincide_con_los_valores_del_registro(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        """La verdad se lee con SQL propio y se opera con `Decimal` (no se fija a mano)."""
        pares = leer_pares_de_campos(
            COD_FORM_COMPROBANTES,
            ctx.username,
            "IMPORTE",
            "IMPORTENETO",
            correlativo=CORRELATIVO_COMPROBANTE,
            engine=ctx.engine,
        )
        assert pares, "el comprobante de la prueba tiene que existir"
        esperado = formatear_numero(
            diferencia(Decimal(str(pares[0]["valor_a"])), Decimal(str(pares[0]["valor_b"])))
        )

        resultado = await ejecutar(
            registro,
            ctx,
            "calcular_entre_campos",
            cod_form=COD_FORM_COMPROBANTES,
            correlativo=CORRELATIVO_COMPROBANTE,
            campo_a="importe",
            campo_b="importe neto",
        )

        assert resultado.ok is True, resultado.error
        assert resultado.data["resultado"] == esperado
        assert esperado in (resultado.texto or "")

    async def test_los_dias_entre_emision_y_vencimiento(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        resultado = await ejecutar(
            registro,
            ctx,
            "calcular_entre_campos",
            cod_form=COD_FORM_COMPROBANTES,
            correlativo=CORRELATIVO_COMPROBANTE,
            campo_a="fecha de emisión",
            campo_b="fecha de vencimiento",
            operacion="dias",
        )

        assert resultado.ok is True, resultado.error
        assert "día" in (resultado.texto or "")
        assert isinstance(resultado.data["resultado"], str)

    async def test_el_agregado_suma_las_diferencias(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        resultado = await ejecutar(
            registro,
            ctx,
            "calcular_entre_campos",
            cod_form=1092,
            campo_a="importe",
            campo_b="importe neto",
            desde="2026-08-01",
            hasta="2026-08-31",
        )

        assert resultado.ok is True, resultado.error
        assert resultado.data["registros"] > 1
        assert resultado.data["resultado"]

    async def test_solo_entran_los_registros_con_los_dos_valores(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        """Un registro sin uno de los dos campos no puede aportar una resta."""
        resultado = await ejecutar(
            registro,
            ctx,
            "calcular_entre_campos",
            cod_form=1092,
            campo_a="importe",
            campo_b="importe neto",
            estado="RECHAZADO",
        )

        assert resultado.ok is True, resultado.error
        assert resultado.data["registros"] + resultado.data["descartados_sin_dato"] > 0

    async def test_una_operacion_numerica_con_un_campo_de_texto_se_rechaza_con_salida(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        resultado = await ejecutar(
            registro,
            ctx,
            "calcular_entre_campos",
            cod_form=1092,
            correlativo=CORRELATIVO_COMPROBANTE,
            campo_a="importe",
            campo_b="tipo de comprobante",
        )

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == "ARGUMENTO_INVALIDO"
        assert "dias" in " ".join(resultado.error.suggestions or [])

    async def test_los_dias_necesitan_dos_fechas(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        resultado = await ejecutar(
            registro,
            ctx,
            "calcular_entre_campos",
            cod_form=1092,
            correlativo=CORRELATIVO_COMPROBANTE,
            campo_a="importe",
            campo_b="importe neto",
            operacion="dias",
        )

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == "ARGUMENTO_INVALIDO"
        assert "FECHA" in resultado.error.message

    async def test_el_mismo_campo_dos_veces_no_tiene_sentido(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        resultado = await ejecutar(
            registro,
            ctx,
            "calcular_entre_campos",
            cod_form=1092,
            correlativo=CORRELATIVO_COMPROBANTE,
            campo_a="importe",
            campo_b="importe",
        )

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == "ARGUMENTO_INVALIDO"


class TestVariasCondicionesDelDetalle:
    """Varias condiciones del detalle en un mismo conteo (T9.9).

    Nació de una pregunta real —«¿cuántos comprobantes aceptados por SUNAT que están afectos a
    detracción tienen pendiente el pago de la autodetracción?»—. La auditoría del turno muestra al
    modelo pidiendo **esta misma llamada** (`contar_registros_por_campo` con `filtros`) y
    recibiendo un rechazo por argumento inválido; después contó las tres condiciones por separado
    (414, 149, 148) y cerró con la reserva honesta. La intersección no se puede obtener sumando ni
    restando conteos: la calcula SQL, y aquí se comprueba contra la verdad recalculada aparte.
    """

    async def test_las_tres_condiciones_dan_la_interseccion(
        self, registro: ToolRegistry, ctx: ToolContext, sqlserver: Engine
    ) -> None:
        verdad = int(
            run_query(
                ACEPTADOS_CON_DETRACCION_SIN_PAGO_1092,
                {"cod_form": COD_FORM_COMPROBANTES, "username": USUARIO},
                engine=sqlserver,
            )[0]["n"]
        )

        resultado = await ejecutar(
            registro,
            ctx,
            "contar_registros_por_campo",
            cod_form=COD_FORM_COMPROBANTES,
            campo="pago de la autodetracción",
            valor="NO",
            filtros=[
                {"campo": "respuesta de validez CPE SUNAT", "valor": "ACEPTADO"},
                {"campo": "afecto a detracción", "valor": "SI"},
            ],
        )

        assert resultado.ok is True, resultado.error
        assert verdad > 0
        assert resultado.data["count"] == verdad
        # Las tres condiciones se describen en la respuesta: el agente puede repetirlas.
        assert len(resultado.data["condiciones"]) == 3

    async def test_la_interseccion_no_es_ninguno_de_los_conteos_sueltos(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        """El error que se quería evitar: presentar un conteo suelto como si fuera el cruce."""
        suelto = await ejecutar(
            registro,
            ctx,
            "contar_registros_por_campo",
            cod_form=COD_FORM_COMPROBANTES,
            campo="pago de la autodetracción",
            valor="NO",
        )
        cruzado = await ejecutar(
            registro,
            ctx,
            "contar_registros_por_campo",
            cod_form=COD_FORM_COMPROBANTES,
            campo="pago de la autodetracción",
            valor="NO",
            filtros=[
                {"campo": "respuesta de validez CPE SUNAT", "valor": "ACEPTADO"},
                {"campo": "afecto a detracción", "valor": "SI"},
            ],
        )

        assert suelto.ok is True and cruzado.ok is True
        assert cruzado.data["count"] <= suelto.data["count"]

    async def test_el_orden_de_las_condiciones_no_cambia_el_resultado(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        """La intersección es conmutativa: si no lo fuera, una de las dos llamadas mentiría."""
        condiciones = {
            "campo": "afecto a detracción",
            "valor": "SI",
        }
        con_moneda_de_principal = await ejecutar(
            registro,
            ctx,
            "contar_registros_por_campo",
            cod_form=COD_FORM_COMPROBANTES,
            filtros=[{"campo": "tipo de moneda", "valor": "Soles (S/)"}],
            **condiciones,
        )
        con_moneda_de_filtro = await ejecutar(
            registro,
            ctx,
            "contar_registros_por_campo",
            cod_form=COD_FORM_COMPROBANTES,
            campo="tipo de moneda",
            valor="Soles (S/)",
            filtros=[condiciones],
        )

        assert con_moneda_de_principal.ok is True, con_moneda_de_principal.error
        assert con_moneda_de_filtro.ok is True, con_moneda_de_filtro.error
        assert con_moneda_de_principal.data["count"] == con_moneda_de_filtro.data["count"], (
            "la intersección no puede depender del orden de las condiciones"
        )

    async def test_la_lista_coincide_con_el_conteo_con_las_tres_condiciones(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        argumentos = {
            "cod_form": COD_FORM_COMPROBANTES,
            "campo": "pago de la autodetracción",
            "valor": "NO",
            "filtros": [
                {"campo": "respuesta de validez CPE SUNAT", "valor": "ACEPTADO"},
                {"campo": "afecto a detracción", "valor": "SI"},
            ],
        }
        listado = await ejecutar(registro, ctx, "listar_por_campo", **argumentos)
        conteo = await ejecutar(registro, ctx, "contar_registros_por_campo", **argumentos)

        assert listado.ok is True, listado.error
        assert listado.data["total"] == conteo.data["count"]
        correlativos = [fila["correlativo"] for fila in listado.data["registros"]]
        assert len(correlativos) == len(set(correlativos))

    async def test_sin_filtros_el_conteo_es_el_de_siempre(
        self, registro: ToolRegistry, ctx: ToolContext, sqlserver: Engine
    ) -> None:
        """No regresión: una condición sola (sin `filtros`) sigue dando el mismo número."""
        verdad = contar_por_valor_y_cabecera(
            COD_FORM_COMPROBANTES,
            USUARIO,
            "HAREALIZADOELPAGODELAAUTODETRA",
            "NO",
            engine=sqlserver,
        )

        resultado = await ejecutar(
            registro,
            ctx,
            "contar_registros_por_campo",
            cod_form=COD_FORM_COMPROBANTES,
            campo="pago de la autodetracción",
            valor="NO",
        )

        assert resultado.ok is True
        assert resultado.data["count"] == verdad
        assert len(resultado.data["condiciones"]) == 1

    async def test_mas_de_tres_condiciones_se_rechaza(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        resultado = await ejecutar(
            registro,
            ctx,
            "contar_registros_por_campo",
            cod_form=COD_FORM_COMPROBANTES,
            campo="pago de la autodetracción",
            valor="NO",
            filtros=[
                {"campo": "afecto a detracción", "valor": "SI"},
                {"campo": "tipo de moneda", "valor": "Soles (S/)"},
                {"campo": "respuesta de validez CPE SUNAT", "valor": "ACEPTADO"},
                {"campo": "proveedor", "valor": "WARI SERVICE SAC"},
            ],
        )

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == "ARGUMENTO_INVALIDO"
        assert "3" in resultado.error.message

    async def test_un_valor_que_no_existe_en_el_campo_no_devuelve_cero(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        """Un 0 silencioso es una respuesta falsa (T9.9b).

        El agente filtró por «Consulta de Validez CPE SUNAT = ACEPTADO» —un campo CALCULATED que
        guarda la **trama** de la consulta (`RUC|tipo|serie|...`), no un estado— y recibió un 0 que
        se lee como «no hay ninguno», cuando el dato estaba en «Respuesta de Validez CPE SUNAT».
        """
        resultado = await ejecutar(
            registro,
            ctx,
            "contar_registros_por_campo",
            cod_form=COD_FORM_COMPROBANTES,
            campo="consulta de validez CPE SUNAT",
            valor="ACEPTADO",
        )

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == "VALOR_NO_VALIDO"
        assert "ACEPTADO" in resultado.error.message
        # El rechazo dice **en qué campo** existe el valor: sin eso el agente se quedaba ahí y
        # preguntaba al usuario por nombres de campos (medido en el golden).
        assert "Respuesta de Validez CPE SUNAT" in resultado.error.message
        assert resultado.error.suggestions

    async def test_la_lista_con_un_valor_inexistente_tambien_lo_dice(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        resultado = await ejecutar(
            registro,
            ctx,
            "listar_por_campo",
            cod_form=COD_FORM_COMPROBANTES,
            campo="consulta de validez CPE SUNAT",
            valor="ACEPTADO",
        )

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == "VALOR_NO_VALIDO"

    async def test_un_cero_legitimo_sigue_siendo_cero(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        """El otro cero: el valor **existe** en el campo y el cruce no tiene registros.

        Es un dato (no hay ninguno de ese año), así que no puede convertirse en un rechazo.
        """
        resultado = await ejecutar(
            registro,
            ctx,
            "contar_registros_por_campo",
            cod_form=COD_FORM_COMPROBANTES,
            campo="afectos a detracción",
            valor="SI",
            desde="2000-01-01",
            hasta="2000-12-31",
        )

        assert resultado.ok is True, resultado.error
        assert resultado.data["count"] == 0

    async def test_los_duplicados_del_detalle_no_recortan_la_lista(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        """El tope de la lista cuenta **registros**, no filas del detalle (RF-22).

        Defecto cazado midiendo esta misma pregunta: el detalle devuelve dos filas del mismo campo
        para un registro (una con valor mostrado y otra sin él), las dos entraban en el `TOP` y la
        lista salía a la mitad —25 correlativos de 142 registros—. El conteo sí decía 142.
        """
        argumentos = {
            "cod_form": COD_FORM_COMPROBANTES,
            "campo": "pago de la autodetracción",
            "valor": "NO",
            "filtros": [
                {"campo": "respuesta de validez CPE SUNAT", "valor": "ACEPTADO"},
                {"campo": "afecto a detracción", "valor": "SI"},
            ],
        }
        listado = await ejecutar(registro, ctx, "listar_por_campo", limite=150, **argumentos)
        conteo = await ejecutar(registro, ctx, "contar_registros_por_campo", **argumentos)

        assert listado.ok is True, listado.error
        assert listado.data["total"] == conteo.data["count"]
        assert len(listado.data["registros"]) == min(conteo.data["count"], 150)


class TestFiltroDeCabeceraDentroDeFiltros:
    """T9.13: `ESTADO` dentro de `filtros` producía un rechazo **falso**.

    Medido en uso real: el agente puso el **estado** de cabecera dentro de `filtros` y la
    coincidencia difusa llevó `ESTADO` a un campo del detalle que contiene la palabra «Estado»;
    como el valor «RECHAZADO» no existe ahí, la herramienta respondía `VALOR_NO_VALIDO` diciendo
    que «ese valor no existe en el campo», que era falso, y el agente se fue por donde no era (en
    un turno real agotó las 8 iteraciones sin responder). La cabecera se filtra con su argumento.
    """

    async def test_estado_dentro_de_filtros_se_rechaza_guiando_al_argumento(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        resultado = await ejecutar(
            registro,
            ctx,
            "contar_registros_por_campo",
            cod_form=COD_FORM_COMPROBANTES,
            campo="respuesta de validez CPE SUNAT",
            valor="ACEPTADO",
            filtros=[{"campo": "ESTADO", "valor": "RECHAZADO"}],
        )

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == "ARGUMENTO_INVALIDO", resultado.error.message
        assert "cabecera" in resultado.error.message
        assert "`estado`" in resultado.error.message
        # Lo que **no** puede pasar: afirmar que el valor no existe en el campo (era falso).
        assert "no existe" not in resultado.error.message
        assert resultado.error.suggestions
        assert "`estado`" in " ".join(resultado.error.suggestions)

    async def test_el_mismo_caso_con_el_argumento_de_cabecera_cuenta_bien(
        self, registro: ToolRegistry, ctx: ToolContext, sqlserver: Engine
    ) -> None:
        """El camino correcto (`estado=`) coincide con la verdad calculada con SQL propio."""
        verdad = int(
            run_query(
                ACEPTADOS_RECHAZADOS_1092,
                {
                    "cod_form": COD_FORM_COMPROBANTES,
                    "username": USUARIO,
                    "estado": "RECHAZADO",
                },
                engine=sqlserver,
            )[0]["n"]
        )

        resultado = await ejecutar(
            registro,
            ctx,
            "contar_registros_por_campo",
            cod_form=COD_FORM_COMPROBANTES,
            campo="respuesta de validez CPE SUNAT",
            valor="ACEPTADO",
            estado="RECHAZADO",
        )

        assert resultado.ok is True, resultado.error
        assert resultado.data["count"] == verdad

    async def test_listar_por_campo_tambien_lo_rechaza(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        """El guard vive en `resolver_filtros`: vale para todas las tools que aceptan `filtros`."""
        resultado = await ejecutar(
            registro,
            ctx,
            "listar_por_campo",
            cod_form=COD_FORM_COMPROBANTES,
            campo="respuesta de validez CPE SUNAT",
            valor="ACEPTADO",
            filtros=[{"campo": "anulados", "valor": "NO"}],
        )

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == "ARGUMENTO_INVALIDO"
        assert "`anulado`" in resultado.error.message

    async def test_un_campo_del_detalle_con_la_palabra_estado_no_se_confunde(
        self, registro: ToolRegistry, ctx: ToolContext
    ) -> None:
        """No regresión: `ESTADODECONTRIBUYENTESUNAT` es un campo del detalle y no es «cabecera»."""
        resultado = await ejecutar(
            registro,
            ctx,
            "contar_registros_por_campo",
            cod_form=COD_FORM_COMPROBANTES,
            campo="afectos a detracción",
            valor="SI",
            filtros=[{"campo": "ESTADODECONTRIBUYENTESUNAT", "valor": "ACTIVO"}],
        )

        assert not (
            resultado.ok is False
            and resultado.error is not None
            and "cabecera" in resultado.error.message
        ), resultado.error.message if resultado.error else ""


def _mes_anterior(engine: Engine) -> tuple[date, date]:
    """Primer y último día del mes anterior al del registro más reciente del 1092.

    Se calcula desde la BD para que la prueba no dependa de la fecha del sistema ni fije
    números que cambian cuando entran datos nuevos.
    """
    filas = run_query(
        "SELECT MAX(FechaRegistro) AS maxima FROM dbo.UFN_FORMITEM(1092, :username)",
        {"username": USUARIO},
        engine=engine,
    )
    inicio_del_mes = filas[0]["maxima"].replace(day=1)
    fin = (inicio_del_mes - timedelta(days=1)).date()
    return fin.replace(day=1), fin
