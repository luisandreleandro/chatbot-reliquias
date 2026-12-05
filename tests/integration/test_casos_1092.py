"""Valores reales de los casos del formulario 1092 (Registro de Comprobantes).

Calcula la **verdad** con SQL directo sobre `UFN_FORMITEM` / `UFN_FORMITEM_DETALLE` para los
casos del golden set del 1092 y deja constancia de los hallazgos de las listas de selección
(`TieneListaSeleccion` / `ValorListaSeleccion`) y de las filas duplicadas.

Se ejecuta con `-s` para ver el informe: `pytest tests/integration/test_casos_1092.py -s`.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import Engine

from app.db import detalle_repo, formitem_repo
from app.db.detalle_repo import FiltroCampo
from app.db.formitem_repo import FiltroRegistros
from app.db.mssql import run_query

pytestmark = pytest.mark.integration

COD_FORM = 1092
_CTX = {"cod_form": COD_FORM}

# --- Caso 1: comprobantes por estado (cabecera) -------------------------------------
POR_ESTADO = """
SELECT Estado, COUNT(*) AS n
FROM dbo.UFN_FORMITEM(:cod_form, :username)
GROUP BY Estado
ORDER BY n DESC, Estado
"""

# --- Caso 2: comprobante con mayor importe, filtrando por listas de selección --------
# `MAX` sobre la lista resuelve además el caso de filas duplicadas (elige el valor no vacío).
PIVOTE_POR_REGISTRO = """
WITH det AS (
    SELECT CodItem, Correlativo, NombreCampo, Valor, ValorListaSeleccion
    FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
),
piv AS (
    SELECT CodItem,
           MAX(Correlativo) AS correlativo,
           MAX(CASE WHEN NombreCampo = 'TIPODECOMPROBANTE' THEN ValorListaSeleccion END) AS tipo,
           MAX(CASE WHEN NombreCampo = 'TIPODEMONEDA' THEN Valor END) AS moneda_codigo,
           MAX(TRY_CAST(CASE WHEN NombreCampo = 'IMPORTE'
                             THEN Valor END AS DECIMAL(18,4))) AS importe
    FROM det
    GROUP BY CodItem
)
SELECT TOP (:limite) correlativo, tipo, moneda_codigo, importe
FROM piv
WHERE tipo = :tipo AND moneda_codigo = :moneda
ORDER BY importe DESC
"""

# --- Caso 3: comprobantes registrados en un mes (cabecera) ---------------------------
CONTAR_POR_MES_REGISTRO = """
SELECT COUNT(*) AS n
FROM dbo.UFN_FORMITEM(:cod_form, :username)
WHERE FechaRegistro >= :desde AND FechaRegistro < :hasta
"""

CONTAR_POR_MES_EMISION = """
SELECT COUNT(DISTINCT CodItem) AS n
FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
WHERE NombreCampo = 'FECHADEEMISIN'
  AND TRY_CAST(REPLACE(LEFT(Valor, 10), '-', '') AS INT) >= :desde_num
  AND TRY_CAST(REPLACE(LEFT(Valor, 10), '-', '') AS INT) < :hasta_num
"""

# --- Caso 4: del mes, afectos a detracción (cabecera ∩ detalle) ----------------------
DEL_MES_AFECTOS_DETRACCION = """
WITH cab AS (
    SELECT CodItem
    FROM dbo.UFN_FORMITEM(:cod_form, :username)
    WHERE FechaRegistro >= :desde AND FechaRegistro < :hasta
),
det AS (
    SELECT DISTINCT CodItem
    FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
    WHERE NombreCampo = 'ELCOMPROBANTEQUEESTPRESENTANDO' AND Valor = :valor
)
SELECT COUNT(*) AS n FROM cab WHERE CodItem IN (SELECT CodItem FROM det)
"""

# --- Diagnóstico de listas de selección y duplicados --------------------------------
PARES_DE_LISTA = """
SELECT NombreCampo, Valor AS codigo, ValorListaSeleccion AS mostrado, COUNT(*) AS n
FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
WHERE TieneListaSeleccion = 'SI' AND NombreCampo = :campo
GROUP BY NombreCampo, Valor, ValorListaSeleccion
ORDER BY NombreCampo, n DESC, Valor, mostrado
"""


def _ctx(username: str, **extra: object) -> dict[str, object]:
    return {**_CTX, "username": username, **extra}


class TestCaso1PorEstado:
    """«¿Cuántos comprobantes tienen estado RECHAZADO?»"""

    def test_conteo_por_estado(self, sqlserver: Engine, username: str) -> None:
        filas = run_query(POR_ESTADO, _ctx(username), engine=sqlserver)
        por_estado = {str(f["Estado"]): int(f["n"]) for f in filas}

        print(f"\n[1092] conteo por estado: {por_estado}")
        assert por_estado["RECHAZADO"] == 36
        assert sum(por_estado.values()) == 426


class TestCaso2MayorMonto:
    """«¿Cuál es el comprobante de RECIBO POR HONORARIOS con mayor monto en dólares?»"""

    def test_mayor_importe_en_usd(self, sqlserver: Engine, username: str) -> None:
        filas = run_query(
            PIVOTE_POR_REGISTRO,
            _ctx(username, tipo="RECIBO POR HONORARIOS", moneda="USD", limite=5),
            engine=sqlserver,
        )

        for fila in filas:
            print(
                f"[1092] {fila['correlativo']} · RECIBO POR HONORARIOS · "
                f"{fila['moneda_codigo']} · {fila['importe']}"
            )
        assert filas, "no se encontró ningún RECIBO POR HONORARIOS en USD"
        assert filas[0]["importe"] is not None

    def test_el_tipo_se_resuelve_por_el_valor_mostrado(
        self, sqlserver: Engine, username: str
    ) -> None:
        """`R1` es el código; `RECIBO POR HONORARIOS` solo existe en `ValorListaSeleccion`."""
        pares = run_query(
            PARES_DE_LISTA, _ctx(username, campo="TIPODECOMPROBANTE"), engine=sqlserver
        )
        mapa = {str(p["codigo"]): str(p["mostrado"]) for p in pares}

        print(f"\n[1092] TIPODECOMPROBANTE código -> mostrado: {mapa}")
        assert mapa["R1"] == "RECIBO POR HONORARIOS"

        # Filtrar por el texto mostrado contra `Valor` devuelve 0 filas.
        por_codigo = run_query(
            "SELECT COUNT(DISTINCT CodItem) AS n"
            " FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)"
            " WHERE NombreCampo = 'TIPODECOMPROBANTE' AND Valor = 'RECIBO POR HONORARIOS'",
            _ctx(username),
            engine=sqlserver,
        )
        assert int(por_codigo[0]["n"] or 0) == 0

    def test_moneda_por_codigo_y_por_texto_mostrado(self, sqlserver: Engine, username: str) -> None:
        pares = run_query(PARES_DE_LISTA, _ctx(username, campo="TIPODEMONEDA"), engine=sqlserver)
        mapa = {str(p["codigo"]): str(p["mostrado"]) for p in pares}

        print(f"[1092] TIPODEMONEDA código -> mostrado: {mapa}")
        assert mapa["USD"] == "Dólares americanos (USD)"
        assert mapa["PEN"] == "Soles (S/)"


class TestCaso3PorMes:
    """«¿Cuántos comprobantes se registraron en agosto del 2026?»"""

    def test_conteo_de_agosto(self, sqlserver: Engine, username: str) -> None:
        filas = run_query(
            CONTAR_POR_MES_REGISTRO,
            _ctx(username, desde="2026-08-01", hasta="2026-09-01"),
            engine=sqlserver,
        )
        n = int(filas[0]["n"] or 0)

        print(f"\n[1092] registrados en agosto 2026 (FechaRegistro): {n}")
        assert 0 < n < 426

    def test_la_fecha_de_registro_es_coherente_con_la_de_emision(
        self, sqlserver: Engine, username: str
    ) -> None:
        """Compara ambos meses para decidir qué campo interpreta «se registraron»."""
        registro = int(
            run_query(
                CONTAR_POR_MES_REGISTRO,
                _ctx(username, desde="2026-08-01", hasta="2026-09-01"),
                engine=sqlserver,
            )[0]["n"]
            or 0
        )
        emision = int(
            run_query(
                CONTAR_POR_MES_EMISION,
                _ctx(username, desde_num=20260801, hasta_num=20260901),
                engine=sqlserver,
            )[0]["n"]
            or 0
        )

        print(f"[1092] agosto 2026 → registrados={registro}  emitidos={emision}")
        assert registro > 0 and emision > 0


class TestCaso4Detraccion:
    """«¿Cuántos comprobantes del mes de agosto están afectos a detracción?»"""

    def test_conteo_agosto_afectos(self, sqlserver: Engine, username: str) -> None:
        filas = run_query(
            DEL_MES_AFECTOS_DETRACCION,
            _ctx(username, desde="2026-08-01", hasta="2026-09-01", valor="SI"),
            engine=sqlserver,
        )
        n = int(filas[0]["n"] or 0)

        print(f"\n[1092] agosto 2026 afectos a detracción: {n}")
        assert n > 0

    def test_el_campo_de_detraccion_es_el_de_la_pregunta(
        self, sqlserver: Engine, username: str
    ) -> None:
        """«...los comprobantes que están afectos a detracción...» = este campo con valor `SI`."""
        pares = run_query(
            PARES_DE_LISTA, _ctx(username, campo="ELCOMPROBANTEQUEESTPRESENTANDO"), engine=sqlserver
        )
        mapa = {str(p["codigo"]): int(p["n"]) for p in pares}

        print(f"[1092] ELCOMPROBANTEQUEESTPRESENTANDO: {mapa}")
        assert mapa.get("SI", 0) > 0 and mapa.get("NO", 0) > 0


class TestDuplicadosDeListas:
    """La función duplica filas cuando la lista tiene dos valores para el mismo código."""

    def test_campo_con_lista_duplicada(self, sqlserver: Engine, username: str) -> None:
        pares = run_query(
            PARES_DE_LISTA,
            _ctx(username, campo="HAREALIZADOELPAGODELAAUTODETRA"),
            engine=sqlserver,
        )
        codigos_no = [p for p in pares if str(p["codigo"]) == "NO"]

        resumen = [(p["codigo"], p["mostrado"], p["n"]) for p in pares]
        print(f"\n[1092] HAREALIZADOELPAGODELAAUTODETRA: {resumen}")
        assert len(codigos_no) > 1, "se esperaban dos filas para el código NO (lista duplicada)"
        assert sum(int(p["n"]) for p in pares) > 426, "las filas duplicadas superan el total"

    def test_contar_filas_no_equivale_a_contar_registros(
        self, sqlserver: Engine, username: str
    ) -> None:
        """Contar filas infla el resultado; hay que contar `CodItem` distintos."""
        filas = run_query(
            "SELECT COUNT(*) AS filas, COUNT(DISTINCT CodItem) AS registros"
            " FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)"
            " WHERE NombreCampo = 'HAREALIZADOELPAGODELAAUTODETRA'",
            _ctx(username),
            engine=sqlserver,
        )
        filas_totales = int(filas[0]["filas"] or 0)
        registros = int(filas[0]["registros"] or 0)

        print(f"[1092] autodetracción: filas={filas_totales} registros_distintos={registros}")
        assert filas_totales > registros

    def test_el_max_sobre_la_lista_elige_el_valor_no_vacio(
        self, sqlserver: Engine, username: str
    ) -> None:
        """Agrupando por código, `MAX(ValorListaSeleccion)` descarta la variante vacía.

        Solo los registros sin dato (`Valor = ''`) conservan una cadena vacía, que es correcto.
        """
        filas = run_query(
            "SELECT Valor AS codigo, MAX(ValorListaSeleccion) AS mostrado,"
            "       COUNT(DISTINCT CodItem) AS registros, COUNT(*) AS filas"
            " FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)"
            " WHERE NombreCampo = 'HAREALIZADOELPAGODELAAUTODETRA'"
            " GROUP BY Valor ORDER BY codigo",
            _ctx(username),
            engine=sqlserver,
        )
        mapa = {str(f["codigo"]): str(f["mostrado"]) for f in filas}

        print(f"[1092] autodetracción código -> mostrado tras MAX: {mapa}")
        assert mapa == {"": "", "NO": "NO", "SI": "SI"}

        # Para los registros con dato, el valor mostrado ya no depende de la fila elegida.
        registros_no = next(int(f["registros"]) for f in filas if str(f["codigo"]) == "NO")
        assert registros_no == 148


class TestImporteNumerico:
    """El importe se interpreta con `parse_decimal` (punto decimal)."""

    def test_importes_del_1092(self, sqlserver: Engine, username: str) -> None:
        filas = run_query(
            "SELECT TOP (3) Correlativo, Valor FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)"
            " WHERE NombreCampo = 'IMPORTE' AND Valor <> ''"
            " ORDER BY TRY_CAST(Valor AS DECIMAL(18,4)) DESC",
            _ctx(username),
            engine=sqlserver,
        )
        importes = [Decimal(str(f["Valor"])) for f in filas]

        print(f"\n[1092] mayores importes: {importes}")
        assert importes == sorted(importes, reverse=True)


class TestRepositoriosCasos1092:
    """Los repositorios responden los 4 casos sin LLM (T1.5/T1.9/T1.11)."""

    AGOSTO = (date(2026, 8, 1), date(2026, 8, 31))

    def test_caso1_comprobantes_rechazados(self, sqlserver: Engine, username: str) -> None:
        resumen = formitem_repo.contar_registros(
            COD_FORM, username, FiltroRegistros(estado="RECHAZADO"), engine=sqlserver
        )

        assert resumen.total == 36
        assert resumen.por_estado == {"RECHAZADO": 36}

    def test_caso2_recibo_por_honorarios_de_mayor_importe(
        self, sqlserver: Engine, username: str
    ) -> None:
        resultados = detalle_repo.extremo_numerico(
            COD_FORM,
            username,
            "IMPORTE",
            filtros=[
                FiltroCampo("TIPODECOMPROBANTE", "RECIBO POR HONORARIOS"),
                FiltroCampo("TIPODEMONEDA", "Dólares americanos (USD)"),
            ],
            engine=sqlserver,
        )

        assert resultados
        assert resultados[0].correlativo == "COM1000000142"
        assert resultados[0].valor == Decimal("12500.0000")

    def test_caso2_acepta_codigos_de_lista(self, sqlserver: Engine, username: str) -> None:
        resultados = detalle_repo.extremo_numerico(
            COD_FORM,
            username,
            "IMPORTE",
            filtros=[
                FiltroCampo("TIPODECOMPROBANTE", "R1"),
                FiltroCampo("TIPODEMONEDA", "USD"),
            ],
            engine=sqlserver,
        )

        assert resultados
        assert resultados[0].correlativo == "COM1000000142"

    def test_caso2_respeta_el_limite_y_ordena_desc(self, sqlserver: Engine, username: str) -> None:
        resultados = detalle_repo.extremo_numerico(
            COD_FORM,
            username,
            "IMPORTE",
            filtros=[FiltroCampo("TIPODECOMPROBANTE", "RECIBO POR HONORARIOS")],
            limite=3,
            engine=sqlserver,
        )

        valores = [r.valor for r in resultados if r.valor is not None]
        assert len(valores) <= 3
        assert valores == sorted(valores, reverse=True)

    def test_caso3_comprobantes_de_agosto(self, sqlserver: Engine, username: str) -> None:
        desde, hasta = self.AGOSTO
        resumen = formitem_repo.contar_registros(
            COD_FORM, username, FiltroRegistros(desde=desde, hasta=hasta), engine=sqlserver
        )

        assert resumen.total == 213

    def test_caso4_agosto_afectos_a_detraccion(self, sqlserver: Engine, username: str) -> None:
        desde, hasta = self.AGOSTO
        total = detalle_repo.contar_por_valor_y_cabecera(
            COD_FORM,
            username,
            "ELCOMPROBANTEQUEESTPRESENTANDO",
            "SI",
            desde=desde,
            hasta=hasta,
            engine=sqlserver,
        )

        assert total == 82

    def test_caso4_sin_filtro_de_fecha_es_el_total(self, sqlserver: Engine, username: str) -> None:
        total = detalle_repo.contar_por_valor_y_cabecera(
            COD_FORM, username, "ELCOMPROBANTEQUEESTPRESENTANDO", "SI", engine=sqlserver
        )

        assert total == 149

    def test_valor_mostrado_de_un_campo_con_lista(self, sqlserver: Engine, username: str) -> None:
        campo = detalle_repo.obtener_valor_campo(
            COD_FORM, username, "COM1000000423", "TIPODECOMPROBANTE", engine=sqlserver
        )

        assert campo is not None
        assert campo.codigo == "01"
        assert campo.tiene_lista is True
        assert campo.valor_mostrado == "FACTURA"
        assert campo.texto == "FACTURA"  # nunca el código

    def test_valor_mostrado_de_una_moneda(self, sqlserver: Engine, username: str) -> None:
        campo = detalle_repo.obtener_valor_campo(
            COD_FORM, username, "COM1000000423", "TIPODEMONEDA", engine=sqlserver
        )

        assert campo is not None
        assert campo.texto == "Dólares americanos (USD)"

    def test_importe_conserva_su_formato_numerico(self, sqlserver: Engine, username: str) -> None:
        campo = detalle_repo.obtener_valor_campo(
            COD_FORM, username, "COM1000000423", "IMPORTE", engine=sqlserver
        )

        assert campo is not None
        assert campo.texto == "10,902.27"
        assert campo.valor.numerico == Decimal("10902.27")

    def test_los_campos_del_registro_no_se_duplican(self, sqlserver: Engine, username: str) -> None:
        campos = detalle_repo.listar_campos_del_registro(
            COD_FORM, username, "COM1000000423", engine=sqlserver
        )
        nombres = [campo.nombre_campo for campo in campos]
        autodetraccion = [c for c in campos if c.nombre_campo == "HAREALIZADOELPAGODELAAUTODETRA"]

        assert len(campos) == 33
        assert len(nombres) == len(set(nombres))
        assert len(autodetraccion) == 1
        assert autodetraccion[0].valor_mostrado == "NO"

    def test_valores_de_lista(self, sqlserver: Engine, username: str) -> None:
        valores = detalle_repo.listar_valores_de_lista(
            COD_FORM, username, "TIPODEMONEDA", engine=sqlserver
        )
        mapa = {valor.codigo: valor.mostrado for valor in valores}

        assert mapa == {"USD": "Dólares americanos (USD)", "PEN": "Soles (S/)"}

    def test_direccion_de_orden_no_permitida(self, sqlserver: Engine, username: str) -> None:
        with pytest.raises(ValueError, match="Dirección no permitida"):
            detalle_repo.extremo_numerico(
                COD_FORM, username, "IMPORTE", direccion="MAYOR", engine=sqlserver
            )

    def test_demasiados_filtros(self, sqlserver: Engine, username: str) -> None:
        with pytest.raises(ValueError, match="máximo"):
            detalle_repo.extremo_numerico(
                COD_FORM,
                username,
                "IMPORTE",
                filtros=[
                    FiltroCampo("A", "1"),
                    FiltroCampo("B", "2"),
                    FiltroCampo("C", "3"),
                    FiltroCampo("D", "4"),
                ],
                engine=sqlserver,
            )
