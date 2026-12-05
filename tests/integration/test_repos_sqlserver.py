"""Pruebas de integración de los repositorios contra SQL Server real (T1.5).

Reproducen las preguntas base del golden set (`docs/07_GOLDEN_SET.md`) **sin LLM**.
Requieren `DATABASE_CHK_URL`; se saltan automáticamente si no hay conexión.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import Engine

from app.db import detalle_repo, formitem_repo
from app.db.formitem_repo import FiltroRegistros
from app.db.mssql import run_query

# Formularios de prueba de `mleandro@hypergis.pe` (docs/06_TAREAS.md).
COD_FORM_CHECKLIST = 1121
COD_FORM_COMPROBANTES = 1092
CORRELATIVO_CHECKLIST = "CHV0000000001"

pytestmark = pytest.mark.integration


class TestCabecera:
    """`UFN_FORMITEM`: conteo, estado y listado de registros."""

    def test_cuenta_los_registros_del_checklist(self, sqlserver: Engine, username: str) -> None:
        resumen = formitem_repo.contar_registros(COD_FORM_CHECKLIST, username, engine=sqlserver)

        assert resumen.total > 0
        # El desglose por estado debe sumar el total (RF-17: no se oculta nada).
        assert sum(resumen.por_estado.values()) == resumen.total
        assert resumen.anulados + (resumen.total - resumen.anulados) == resumen.total

    def test_cuenta_los_registros_de_comprobantes(self, sqlserver: Engine, username: str) -> None:
        resumen = formitem_repo.contar_registros(COD_FORM_COMPROBANTES, username, engine=sqlserver)

        assert resumen.total == 426
        assert resumen.por_estado.get("RECHAZADO") == 36
        assert resumen.por_estado.get("ANULADO") == 1
        assert resumen.anulados == 1

    def test_obtiene_la_cabecera_de_un_registro(self, sqlserver: Engine, username: str) -> None:
        registro = formitem_repo.obtener_registro(
            COD_FORM_CHECKLIST, username, CORRELATIVO_CHECKLIST, engine=sqlserver
        )

        assert registro is not None
        assert registro.correlativo == CORRELATIVO_CHECKLIST
        assert registro.formulario == "Checklist de Cumplimiento"
        assert registro.estado
        assert registro.anulado in (True, False)
        assert registro.finalizado in (True, False)
        assert registro.cod_empresa == 1

    def test_correlativo_inexistente_devuelve_none(self, sqlserver: Engine, username: str) -> None:
        assert (
            formitem_repo.obtener_registro(
                COD_FORM_CHECKLIST, username, "CHV9999999999", engine=sqlserver
            )
            is None
        )

    def test_filtra_por_estado(self, sqlserver: Engine, username: str) -> None:
        resumen = formitem_repo.contar_registros(
            COD_FORM_COMPROBANTES,
            username,
            FiltroRegistros(estado="RECHAZADO"),
            engine=sqlserver,
        )

        assert resumen.total == 36
        assert resumen.por_estado == {"RECHAZADO": 36}

    def test_filtra_por_anulado(self, sqlserver: Engine, username: str) -> None:
        resumen = formitem_repo.contar_registros(
            COD_FORM_COMPROBANTES,
            username,
            FiltroRegistros(anulado=True),
            engine=sqlserver,
        )

        assert resumen.total == 1
        assert resumen.anulados == 1

    def test_los_anulados_no_aparecen_como_no_anulados(
        self, sqlserver: Engine, username: str
    ) -> None:
        anulados = formitem_repo.contar_registros(
            COD_FORM_COMPROBANTES, username, FiltroRegistros(anulado=True), engine=sqlserver
        )
        vigentes = formitem_repo.contar_registros(
            COD_FORM_COMPROBANTES, username, FiltroRegistros(anulado=False), engine=sqlserver
        )

        assert anulados.total + vigentes.total == 426

    def test_filtra_por_rango_de_fechas(self, sqlserver: Engine, username: str) -> None:
        desde = date(2026, 7, 1)
        hasta = date(2026, 7, 3)
        resumen = formitem_repo.contar_registros(
            COD_FORM_COMPROBANTES,
            username,
            FiltroRegistros(desde=desde, hasta=hasta),
            engine=sqlserver,
        )

        assert 0 < resumen.total < 426

    def test_listado_respeta_el_limite_y_ordena_desc(
        self, sqlserver: Engine, username: str
    ) -> None:
        registros = formitem_repo.listar_registros(
            COD_FORM_COMPROBANTES, username, limite=5, engine=sqlserver
        )

        assert len(registros) == 5
        fechas = [r.fecha_registro for r in registros if r.fecha_registro is not None]
        assert fechas == sorted(fechas, reverse=True)

    def test_sin_comentarios_se_normaliza_a_none(self, sqlserver: Engine, username: str) -> None:
        registro = formitem_repo.obtener_registro(
            COD_FORM_COMPROBANTES, username, "COM1000000011", engine=sqlserver
        )

        assert registro is not None
        # En la muestra esta fila trae el literal 'NULL'.
        assert registro.comentarios is None

    def test_descripcion_de_estado_en_lenguaje_natural(
        self, sqlserver: Engine, username: str
    ) -> None:
        registro = formitem_repo.obtener_registro(
            COD_FORM_COMPROBANTES, username, "COM1000000011", engine=sqlserver
        )

        assert registro is not None
        descripcion = registro.descripcion_estado()
        assert "rechazado" in descripcion
        assert "no anulado" in descripcion


class TestDetalle:
    """`UFN_FORMITEM_DETALLE`: valores, checklist y agregaciones."""

    def test_monto_bruto_valorizado_con_moneda(self, sqlserver: Engine, username: str) -> None:
        campo = detalle_repo.obtener_valor_campo(
            COD_FORM_CHECKLIST,
            username,
            CORRELATIVO_CHECKLIST,
            "MONTOBRUTOVALORIZADO",
            engine=sqlserver,
        )

        assert campo is not None
        assert campo.valor.numerico == Decimal("2580")
        assert campo.texto == "2,580.00 USD"
        assert campo.valor.agregable is True

    def test_campo_numerico_vacio_no_se_convierte_en_cero(
        self, sqlserver: Engine, username: str
    ) -> None:
        campo = detalle_repo.obtener_valor_campo(
            COD_FORM_CHECKLIST,
            username,
            CORRELATIVO_CHECKLIST,
            "CARTAFIANZAMONTO",
            engine=sqlserver,
        )

        assert campo is not None
        assert campo.valor.sin_dato is True
        assert campo.texto == "sin dato"

    def test_campo_texto_booleano_se_responde_en_palabras(
        self, sqlserver: Engine, username: str
    ) -> None:
        campo = detalle_repo.obtener_valor_campo(
            COD_FORM_CHECKLIST,
            username,
            CORRELATIVO_CHECKLIST,
            "DOCUMENTACINDESUSTENTOCOMPLETA",
            engine=sqlserver,
        )

        assert campo is not None
        assert campo.texto == "Sí"

    def test_campo_inexistente_devuelve_none(self, sqlserver: Engine, username: str) -> None:
        assert (
            detalle_repo.obtener_valor_campo(
                COD_FORM_CHECKLIST,
                username,
                CORRELATIVO_CHECKLIST,
                "COLORPREFERIDO",
                engine=sqlserver,
            )
            is None
        )

    def test_cuenta_registros_por_ruc_de_contratista(
        self, sqlserver: Engine, username: str
    ) -> None:
        total = detalle_repo.contar_por_valor_campo(
            COD_FORM_CHECKLIST, username, "EMPRESACONTRATISTA", "20513338881", engine=sqlserver
        )
        registros = formitem_repo.contar_registros(COD_FORM_CHECKLIST, username, engine=sqlserver)

        # Se cuentan registros (no filas, D28) y nunca más que los visibles del formulario.
        assert 1 <= total <= registros.total

    def test_el_conteo_por_valor_no_infla_las_filas_duplicadas(
        self, sqlserver: Engine, username: str
    ) -> None:
        """D28: un campo con lista puede repetir filas; el conteo va por `CodItem` distinto."""
        total = detalle_repo.contar_por_valor_campo(
            COD_FORM_COMPROBANTES,
            username,
            "HAREALIZADOELPAGODELAAUTODETRA",
            "NO",
            engine=sqlserver,
        )
        filas = run_query(
            "SELECT COUNT(*) AS n FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username) "
            "WHERE NombreCampo = 'HAREALIZADOELPAGODELAAUTODETRA'",
            {"cod_form": COD_FORM_COMPROBANTES, "username": username},
            engine=sqlserver,
        )

        assert total <= int(filas[0]["n"]), "nunca debe superar el número de filas del detalle"

    def test_lista_los_campos_del_formulario(self, sqlserver: Engine, username: str) -> None:
        campos = detalle_repo.listar_campos(COD_FORM_CHECKLIST, username, engine=sqlserver)
        por_nombre = {campo.nombre_campo: campo for campo in campos}

        assert "MONTOBRUTOVALORIZADO" in por_nombre
        assert por_nombre["MONTOBRUTOVALORIZADO"].tipo_dato == "NUMERIC"
        assert len(por_nombre) == 37

    def test_lista_los_campos_de_un_registro(self, sqlserver: Engine, username: str) -> None:
        campos = detalle_repo.listar_campos_del_registro(
            COD_FORM_CHECKLIST, username, CORRELATIVO_CHECKLIST, engine=sqlserver
        )

        assert len(campos) == 37
        assert {campo.posicion for campo in campos} == {"CABECERA", "CUERPO", "PIE"}

    def test_campos_de_usuario_no_se_marcan_como_dato(
        self, sqlserver: Engine, username: str
    ) -> None:
        campos = {
            campo.nombre_campo: campo
            for campo in detalle_repo.listar_campos_del_registro(
                COD_FORM_CHECKLIST, username, CORRELATIVO_CHECKLIST, engine=sqlserver
            )
        }

        assert campos["USUARIO"].texto == username


class TestChecklist:
    """Conteo de respuestas de checklist (US-3, US-4)."""

    def test_conteo_por_resultado_del_registro(self, sqlserver: Engine, username: str) -> None:
        resumen = detalle_repo.contar_checklist(
            COD_FORM_CHECKLIST,
            username,
            "CUMPLE",
            correlativo=CORRELATIVO_CHECKLIST,
            engine=sqlserver,
        )

        assert resumen.coincidencias == 15
        assert resumen.total_evaluados == 19
        assert resumen.desglose == {"CUMPLE": 15, "NO APLICA": 4}

    def test_no_cumple_es_cero_pero_no_es_un_error(self, sqlserver: Engine, username: str) -> None:
        resumen = detalle_repo.contar_checklist(
            COD_FORM_CHECKLIST,
            username,
            "NO CUMPLE",
            correlativo=CORRELATIVO_CHECKLIST,
            engine=sqlserver,
        )

        assert resumen.coincidencias == 0
        assert resumen.total_evaluados == 19

    def test_conteo_por_seccion(self, sqlserver: Engine, username: str) -> None:
        resumen = detalle_repo.contar_checklist(
            COD_FORM_CHECKLIST,
            username,
            "NO APLICA",
            correlativo=CORRELATIVO_CHECKLIST,
            seccion="COMPROMISOS SOCIALES",
            engine=sqlserver,
        )

        assert resumen.coincidencias == 1

    def test_la_seccion_se_compara_sin_acentos(self, sqlserver: Engine, username: str) -> None:
        con_tildes = detalle_repo.contar_checklist(
            COD_FORM_CHECKLIST,
            username,
            "NO APLICA",
            correlativo=CORRELATIVO_CHECKLIST,
            seccion="GARANTÍAS, SEGUROS Y OBLIGACIONES CONTRACTUALES",
            engine=sqlserver,
        )
        sin_tildes = detalle_repo.contar_checklist(
            COD_FORM_CHECKLIST,
            username,
            "NO APLICA",
            correlativo=CORRELATIVO_CHECKLIST,
            seccion="GARANTIAS, SEGUROS Y OBLIGACIONES CONTRACTUALES",
            engine=sqlserver,
        )

        assert con_tildes.coincidencias == 2
        assert sin_tildes.coincidencias == con_tildes.coincidencias

    def test_seccion_inexistente_devuelve_cero(self, sqlserver: Engine, username: str) -> None:
        resumen = detalle_repo.contar_checklist(
            COD_FORM_CHECKLIST,
            username,
            "NO APLICA",
            correlativo=CORRELATIVO_CHECKLIST,
            seccion="SECCION QUE NO EXISTE",
            engine=sqlserver,
        )

        assert resumen.coincidencias == 0
        assert resumen.total_evaluados == 0

    def test_porcentaje_de_cumplimiento_excluye_no_aplica(
        self, sqlserver: Engine, username: str
    ) -> None:
        resumen = detalle_repo.contar_checklist(
            COD_FORM_CHECKLIST,
            username,
            "CUMPLE",
            correlativo=CORRELATIVO_CHECKLIST,
            engine=sqlserver,
        )

        assert resumen.porcentaje_cumplimiento == 100.0

    def test_sin_correlativo_cuenta_todo_el_formulario(
        self, sqlserver: Engine, username: str
    ) -> None:
        resumen = detalle_repo.contar_checklist(
            COD_FORM_CHECKLIST, username, "CUMPLE", engine=sqlserver
        )

        # Sin correlativo se cuenta todo el formulario: la verdad se recalcula contando los
        # registros visibles del checklist (los datos cambian; ver `07_GOLDEN_SET.md`).
        registros = formitem_repo.contar_registros(COD_FORM_CHECKLIST, username, engine=sqlserver)
        assert resumen.total_evaluados >= 19 * registros.total, (
            f"{resumen.total_evaluados} ítems para {registros.total} registros"
        )
        assert resumen.coincidencias + resumen.desglose.get("NO CUMPLE", 0) <= (
            resumen.total_evaluados
        )


class TestAgregaciones:
    """`agregar_campo_numerico` solo opera sobre campos numéricos."""

    def test_suma_de_monto_bruto(self, sqlserver: Engine, username: str) -> None:
        resumen = detalle_repo.agregar_campo_numerico(
            COD_FORM_CHECKLIST, username, "MONTOBRUTOVALORIZADO", "SUM", engine=sqlserver
        )

        # La suma debe cubrir todos los registros visibles con ese campo, y cada uno supera 0.
        assert resumen.n >= 1
        assert resumen.valor is not None
        assert resumen.valor >= Decimal("2580") * resumen.n

    def test_min_max_son_coherentes(self, sqlserver: Engine, username: str) -> None:
        minimo = detalle_repo.agregar_campo_numerico(
            COD_FORM_CHECKLIST, username, "MONTOBRUTOVALORIZADO", "MIN", engine=sqlserver
        )
        maximo = detalle_repo.agregar_campo_numerico(
            COD_FORM_CHECKLIST, username, "MONTOBRUTOVALORIZADO", "MAX", engine=sqlserver
        )

        assert minimo.valor is not None and maximo.valor is not None
        assert minimo.valor <= maximo.valor

    def test_campo_sin_valores_no_es_cero(self, sqlserver: Engine, username: str) -> None:
        resumen = detalle_repo.agregar_campo_numerico(
            COD_FORM_CHECKLIST, username, "CARTAFIANZAMONTO", "SUM", engine=sqlserver
        )

        assert resumen.n == 0
        assert resumen.sin_dato is True

    def test_operacion_no_permitida(self, sqlserver: Engine, username: str) -> None:
        with pytest.raises(ValueError, match="no permitida"):
            detalle_repo.agregar_campo_numerico(
                COD_FORM_CHECKLIST, username, "MONTOBRUTOVALORIZADO", "MEDIAN", engine=sqlserver
            )

    def test_filtro_por_fecha(self, sqlserver: Engine, username: str) -> None:
        hoy = date.today()
        resumen = detalle_repo.agregar_campo_numerico(
            COD_FORM_CHECKLIST,
            username,
            "MONTOBRUTOVALORIZADO",
            "SUM",
            desde=hoy + timedelta(days=1),
            hasta=hoy + timedelta(days=2),
            engine=sqlserver,
        )

        assert resumen.sin_dato is True


class TestReadOnly:
    """La capa de datos rechaza cualquier escritura antes de tocar el servidor."""

    def test_rechaza_escritura_con_engine_real(self, sqlserver: Engine) -> None:
        from app.db.mssql import ReadOnlyError, run_query

        with pytest.raises(ReadOnlyError):
            run_query("UPDATE dbo.FORMITEM SET cCodEstado = 'X'", engine=sqlserver)
