"""Pruebas unitarias de `app.catalog.datatypes` (con valores reales de la BD)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from app.catalog.datatypes import (
    ZONA_LIMA,
    TipoLogico,
    admite_operacion,
    admite_rango,
    es_consultable,
    es_sin_dato,
    fecha_en_utc,
    formatear_fecha,
    formatear_numero,
    hoy_en_lima,
    interpretar,
    mapear_tipo_dato,
    parse_bool,
    parse_decimal,
    parse_fecha,
    rango_de_fecha,
)


class TestMapearTipoDato:
    """Tipos reales observados con `scripts/discover_catalog.py`."""

    @pytest.mark.parametrize(
        ("tipo_dato", "esperado"),
        [
            ("NUMERIC", TipoLogico.NUMERIC),
            ("TEXT", TipoLogico.TEXT),
            ("DATE", TipoLogico.DATE),
            ("USERLIST", TipoLogico.USER),
            ("CHECKLIST", TipoLogico.CHECKLIST),
            ("FILE", TipoLogico.FILE),
            ("CALCULATED", TipoLogico.CALCULATED),
            ("LABEL", TipoLogico.LABEL),
            ("numeric", TipoLogico.NUMERIC),
        ],
    )
    def test_mapea_los_tipos_conocidos(self, tipo_dato: str, esperado: TipoLogico) -> None:
        assert mapear_tipo_dato(tipo_dato) is esperado

    @pytest.mark.parametrize("tipo_dato", [None, "", "MULTISELECT", "GEO"])
    def test_tipo_desconocido(self, tipo_dato: str | None) -> None:
        assert mapear_tipo_dato(tipo_dato) is TipoLogico.UNKNOWN


class TestEsSinDato:
    """`Comentarios` llega como `NULL`, vacío o el literal 'NULL'."""

    @pytest.mark.parametrize("valor", [None, "", "   ", "NULL", "null", "-"])
    def test_detecta_ausencia_de_dato(self, valor: object) -> None:
        assert es_sin_dato(valor) is True

    @pytest.mark.parametrize("valor", ["0", "NO", "0.0", "NINGUNO"])
    def test_no_confunde_cero_con_ausencia(self, valor: str) -> None:
        assert es_sin_dato(valor) is False


class TestParseDecimal:
    """Formatos numéricos reales: `2580`, `12.00`, `0.0`."""

    @pytest.mark.parametrize(
        ("valor", "esperado"),
        [
            ("2580", Decimal("2580")),
            ("12.00", Decimal("12.00")),
            ("0.0", Decimal("0.0")),
            ("0", Decimal("0")),
            ("1,234.50", Decimal("1234.50")),
        ],
    )
    def test_convierte_numeros(self, valor: str, esperado: Decimal) -> None:
        assert parse_decimal(valor) == esperado

    @pytest.mark.parametrize("valor", ["", "NULL", "NO", "ACEPTADO", "USD"])
    def test_devuelve_none_si_no_es_numero(self, valor: str) -> None:
        assert parse_decimal(valor) is None


class TestParseBool:
    """`Anulado`/`Finalizado` y las preguntas del pie viajan como `SI`/`NO`."""

    @pytest.mark.parametrize("valor", ["SI", "si", "Sí", "S", "1", "true"])
    def test_verdaderos(self, valor: str) -> None:
        assert parse_bool(valor) is True

    @pytest.mark.parametrize("valor", ["NO", "no", "N", "0", "false"])
    def test_falsos(self, valor: str) -> None:
        assert parse_bool(valor) is False

    @pytest.mark.parametrize("valor", ["", "NULL", "ACEPTADO", "202609"])
    def test_no_booleanos(self, valor: str) -> None:
        assert parse_bool(valor) is None


class TestParseFecha:
    """La BD serializa los timestamps en UTC (`2026-07-17T05:00:00.000`)."""

    def test_utc_medianoche_local(self) -> None:
        momento = parse_fecha("2026-07-17T05:00:00.000")

        assert momento is not None
        assert momento.date() == date(2026, 7, 17)
        assert momento.hour == 0
        assert momento.utcoffset() is not None
        assert momento.utcoffset().total_seconds() == -5 * 3600

    def test_fecha_sin_hora_no_se_desplaza(self) -> None:
        momento = parse_fecha("2026-07-17")

        assert momento is not None
        assert momento.date() == date(2026, 7, 17)

    def test_respeta_el_desplazamiento_explicito(self) -> None:
        momento = parse_fecha("2026-07-17T18:00:00Z")

        assert momento is not None
        assert momento.date() == date(2026, 7, 17)
        assert momento.hour == 13

    @pytest.mark.parametrize("valor", ["", "NULL", "no es fecha", "202609"])
    def test_valores_invalidos(self, valor: str) -> None:
        assert parse_fecha(valor) is None


class TestFormateo:
    """Formato de respuesta en es-PE."""

    def test_numero_entero_con_miles(self) -> None:
        assert formatear_numero(Decimal("2580")) == "2,580"

    def test_numero_con_moneda(self) -> None:
        assert formatear_numero(Decimal("2580"), moneda="usd") == "2,580.00 USD"

    def test_numero_decimal(self) -> None:
        assert formatear_numero(Decimal("4062.03")) == "4,062.03"

    def test_fecha(self) -> None:
        momento = parse_fecha("2026-07-17T05:00:00.000")
        assert momento is not None
        assert formatear_fecha(momento) == "17/07/2026"


class TestInterpretar:
    """Contrato único que usan las tools."""

    def test_numeric_vacio_es_sin_dato_y_no_cero(self) -> None:
        resultado = interpretar("", "NUMERIC")

        assert resultado.sin_dato is True
        assert resultado.texto == "sin dato"
        assert resultado.agregable is False
        assert resultado.numerico is None

    def test_numeric_con_moneda(self) -> None:
        resultado = interpretar("2580", "NUMERIC", moneda="USD")

        assert resultado.texto == "2,580.00 USD"
        assert resultado.agregable is True
        assert resultado.numerico == Decimal("2580")

    def test_texto_booleano_se_responde_en_palabras(self) -> None:
        resultado = interpretar("SI", "TEXT")

        assert resultado.tipo_logico is TipoLogico.BOOL
        assert resultado.texto == "Sí"
        assert resultado.booleano is True
        assert resultado.agregable is False

    def test_texto_libre_se_cita_literal(self) -> None:
        resultado = interpretar("IMPLEMENTACIÓN DE CHECKLIST", "TEXT")

        assert resultado.texto == "IMPLEMENTACIÓN DE CHECKLIST"
        assert resultado.tipo_logico is TipoLogico.TEXT

    def test_calculado_compuesto_no_es_agregable(self) -> None:
        crudo = "20513338881|01|E001|183|2026-06-15|4062.03"
        resultado = interpretar(crudo, "CALCULATED")

        assert resultado.texto == crudo
        assert resultado.agregable is False
        assert resultado.tipo_logico is TipoLogico.CALCULATED

    def test_tipo_desconocido_avisa_y_trata_como_texto(self) -> None:
        resultado = interpretar("valor", "MULTISELECT")

        assert resultado.tipo_logico is TipoLogico.UNKNOWN
        assert resultado.advertencia is not None
        assert resultado.texto == "valor"

    def test_fecha_utc_se_presenta_en_formato_local(self) -> None:
        resultado = interpretar("2026-07-17T05:00:00.000", "DATE")

        assert resultado.texto == "17/07/2026"
        assert resultado.agregable is False


class TestOperaciones:
    """Solo `NUMERIC` admite agregaciones."""

    @pytest.mark.parametrize("operacion", ["SUM", "AVG", "MIN", "MAX", "COUNT"])
    def test_numeric_admite_operaciones(self, operacion: str) -> None:
        assert admite_operacion("NUMERIC", operacion) is True

    @pytest.mark.parametrize("tipo", ["TEXT", "DATE", "CALCULATED", "FILE", None])
    def test_otros_tipos_no_admiten_agregacion(self, tipo: str | None) -> None:
        assert admite_operacion(tipo, "SUM") is False

    def test_operacion_desconocida(self) -> None:
        assert admite_operacion("NUMERIC", "MEDIAN") is False


class TestEsConsultable:
    """`LABEL` nunca aporta datos."""

    def test_label_no_es_consultable(self) -> None:
        assert es_consultable("LABEL") is False

    @pytest.mark.parametrize("tipo", ["TEXT", "NUMERIC", "DATE", "FILE"])
    def test_otros_tipos_si(self, tipo: str) -> None:
        assert es_consultable(tipo) is True


class TestAdmiteRango:
    """Comparar con `<`/`>` solo tiene sentido en fechas."""

    @pytest.mark.parametrize("tipo", ["DATE", "DATETIME", "date"])
    def test_las_fechas_si(self, tipo: str) -> None:
        assert admite_rango(tipo) is True

    @pytest.mark.parametrize("tipo", ["TEXT", "NUMERIC", "CHECKLIST", "FILE", None, ""])
    def test_el_resto_no(self, tipo: str | None) -> None:
        assert admite_rango(tipo) is False


class TestHoyEnLima:
    """El «hoy» del agente es el de Lima, no el del servidor (D59).

    Un servidor en UTC va cinco horas por delante: a las 23:00 de Lima ya diría que es mañana, y
    una pregunta como «¿cuántos han vencido antes de hoy?» contaría un día de más. Se vio al
    calcular la verdad del golden con `date.today()`.
    """

    def test_de_noche_en_utc_todavia_es_hoy_en_lima(self) -> None:
        # 2026-09-30T03:00Z = 2026-09-29 22:00 en Lima
        momento = datetime(2026, 9, 30, 3, 0, tzinfo=UTC)

        assert hoy_en_lima(momento) == date(2026, 9, 29)

    def test_de_madrugada_en_utc_ya_es_hoy_en_lima(self) -> None:
        # 2026-09-30T05:00Z = 2026-09-30 00:00 en Lima
        momento = datetime(2026, 9, 30, 5, 0, tzinfo=UTC)

        assert hoy_en_lima(momento) == date(2026, 9, 30)

    def test_sin_momento_usa_el_reloj_en_hora_de_lima(self) -> None:
        assert hoy_en_lima() == datetime.now(UTC).astimezone(ZONA_LIMA).date()

    def test_una_hora_sin_zona_se_interpreta_como_utc(self) -> None:
        """Defensa: nunca debería pasar, pero no puede devolver un día al azar."""
        assert hoy_en_lima(datetime(2026, 9, 30, 3, 0)) == date(2026, 9, 29)


class TestRangoDeFecha:
    """La comparación es por **día completo en hora de Lima**, expresado en instantes UTC.

    Los `DATE` del detalle llegan como `2026-07-17T05:00:00.000` (medianoche en Lima, en UTC), así
    que el límite tiene que viajar ya convertido: comparar contra `2026-09-29` a secas movería el
    borde del día cinco horas y contaría de más o de menos.
    """

    def test_la_medianoche_local_es_las_cinco_utc(self) -> None:
        assert fecha_en_utc(date(2026, 9, 29)) == datetime(2026, 9, 29, 5, tzinfo=UTC)

    def test_antes_de_un_dia(self) -> None:
        desde, hasta = rango_de_fecha(date(2026, 9, 29), "<")

        assert desde is None
        assert hasta == datetime(2026, 9, 29, 5, tzinfo=UTC)

    def test_hasta_un_dia_inclusive_usa_el_dia_siguiente(self) -> None:
        desde, hasta = rango_de_fecha(date(2026, 9, 29), "<=")

        assert desde is None
        assert hasta == datetime(2026, 9, 30, 5, tzinfo=UTC)

    def test_despues_de_un_dia_empieza_al_dia_siguiente(self) -> None:
        desde, hasta = rango_de_fecha(date(2026, 9, 29), ">")

        assert desde == datetime(2026, 9, 30, 5, tzinfo=UTC)
        assert hasta is None

    def test_desde_un_dia_inclusive(self) -> None:
        desde, hasta = rango_de_fecha(date(2026, 9, 29), ">=")

        assert desde == datetime(2026, 9, 29, 5, tzinfo=UTC)
        assert hasta is None

    def test_el_ultimo_dia_del_anio_suma_bien(self) -> None:
        _, hasta = rango_de_fecha(date(2026, 12, 31), "<=")

        assert hasta == datetime(2027, 1, 1, 5, tzinfo=UTC)

    def test_un_operador_que_no_es_de_rango_falla(self) -> None:
        with pytest.raises(ValueError, match="Operador de rango"):
            rango_de_fecha(date(2026, 9, 29), "=")
