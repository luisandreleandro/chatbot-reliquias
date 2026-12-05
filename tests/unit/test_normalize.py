"""Pruebas unitarias de `app.catalog.normalize` (casos del golden set)."""

from __future__ import annotations

from typing import ClassVar

import pytest

from app.catalog.normalize import (
    extract_correlativo,
    extract_correlativos,
    extract_ruc,
    norm,
    norm_code,
    normalize_checklist_result,
    ordenar_por_coincidencia,
    puntuar_etiqueta,
    strip_accents,
    tokens_significativos,
)


class TestStripAccents:
    """Los textos de la BD y del usuario llegan con y sin tildes."""

    def test_quita_diacriticos(self) -> None:
        assert strip_accents("GARANTÍAS, SEGUROS Y OBLIGACIONES CONTRACTUALES") == (
            "GARANTIAS, SEGUROS Y OBLIGACIONES CONTRACTUALES"
        )

    def test_conserva_la_ene(self) -> None:
        assert strip_accents("periodo año") == "periodo ano"

    def test_no_altera_texto_plano(self) -> None:
        assert strip_accents("CHV0000000001") == "CHV0000000001"


class TestNorm:
    """Normalización para comparar etiquetas, secciones y valores."""

    def test_secciones_del_checklist_1121(self) -> None:
        assert norm("SEGURIDAD, SALUD OCUPACIONAL Y MEDIO AMBIENTE (SSO)") == (
            "seguridad salud ocupacional y medio ambiente sso"
        )
        assert norm("GARANTÍAS, SEGUROS Y OBLIGACIONES CONTRACTUALES") == (
            "garantias seguros y obligaciones contractuales"
        )

    def test_colapsa_espacios_y_puntuacion(self) -> None:
        assert norm("  Medio   AMBIENTE — ") == "medio ambiente"

    def test_es_idempotente(self) -> None:
        texto = "COMPROMISOS SOCIALES"
        assert norm(norm(texto)) == norm(texto)

    def test_texto_vacio(self) -> None:
        assert norm("   ") == ""


class TestNormCode:
    """Los `NombreCampo` no llevan espacios (p. ej. `REAUSUARIAOPERACIN`)."""

    def test_une_palabras_y_pasa_a_mayusculas(self) -> None:
        assert norm_code("área usuaria / operación") == "AREAUSUARIAOPERACION"

    def test_no_altera_un_codigo(self) -> None:
        assert norm_code("MONTOBRUTOVALORIZADO") == "MONTOBRUTOVALORIZADO"


class TestExtractCorrelativo:
    """Extracción del correlativo desde lenguaje natural."""

    @pytest.mark.parametrize(
        ("texto", "esperado"),
        [
            ("¿Cuál es el monto bruto valorizado del item CHV0000000001?", "CHV0000000001"),
            ("cuánto es el bruto valorizado del registro chv0000000001", "CHV0000000001"),
            ("dame el monto del (CHV0000000001).", "CHV0000000001"),
            ("registros de COM1000000011", "COM1000000011"),
        ],
    )
    def test_extrae_el_correlativo(self, texto: str, esperado: str) -> None:
        assert extract_correlativo(texto) == esperado

    @pytest.mark.parametrize(
        "texto",
        [
            "¿cuántos registros rechazados hay?",
            "monto 2580 del periodo 202609",
            "RUC 20513338881",
        ],
    )
    def test_no_inventa_correlativos(self, texto: str) -> None:
        assert extract_correlativo(texto) is None

    def test_devuelve_varios_sin_repetir(self) -> None:
        texto = "compara CHV0000000001 con CHV0000000002 y otra vez CHV0000000001"
        assert extract_correlativos(texto) == ["CHV0000000001", "CHV0000000002"]


class TestExtractRuc:
    """RUC peruano: 11 dígitos."""

    def test_extrae_el_ruc(self) -> None:
        assert extract_ruc("cuántos registros tiene la contratista con RUC 20513338881") == (
            "20513338881"
        )

    def test_no_confunde_el_correlativo_con_un_ruc(self) -> None:
        assert extract_ruc("monto de CHV0000000001") is None

    def test_no_confunde_montos(self) -> None:
        assert extract_ruc("el monto es 2580") is None


class TestNormalizeChecklistResult:
    """Sinónimos del usuario → valor canónico del checklist."""

    @pytest.mark.parametrize(
        ("texto", "esperado"),
        [
            ("NO CUMPLE", "NO CUMPLE"),
            ("no cumple", "NO CUMPLE"),
            ("incumple", "NO CUMPLE"),
            ("incumplimientos", "NO CUMPLE"),
            ("NC", "NO CUMPLE"),
            ("no conforme", "NO CUMPLE"),
            ("CUMPLE", "CUMPLE"),
            ("conformes", "CUMPLE"),
            ("N/A", "NO APLICA"),
            ("n a", "NO APLICA"),
            ("no aplica", "NO APLICA"),
            ("no aplicable", "NO APLICA"),
        ],
    )
    def test_reconoce_sinonimos(self, texto: str, esperado: str) -> None:
        assert normalize_checklist_result(texto) == esperado

    @pytest.mark.parametrize("texto", ["", "   ", "no sé", "aprobado", "pendiente"])
    def test_devuelve_none_si_no_reconoce(self, texto: str) -> None:
        assert normalize_checklist_result(texto) is None


class TestTokens:
    """Separación en palabras, sin palabras vacías del español."""

    def test_quita_palabras_vacias(self) -> None:
        assert tokens_significativos("los comprobantes que están afectos a detracción") == [
            "comprobantes",
            "afectos",
            "detraccion",
        ]

    def test_si_todo_son_palabras_vacias_devuelve_las_originales(self) -> None:
        assert tokens_significativos("que es lo que") == ["que", "es", "lo", "que"]


class TestPuntuarEtiqueta:
    """Resolución de campos cuando el usuario solo dice un fragmento (`09 §3.3`)."""

    ETIQUETA_DETRACCION = "¿El comprobante que está presentando está afecta a detracción?"
    ETIQUETA_AUTODETRACCION = "¿Ha realizado el pago de la autodetracción?"

    def test_coincidencia_exacta(self) -> None:
        assert puntuar_etiqueta("Proveedor", "Proveedor") == 100.0

    def test_ignora_tildes_y_mayusculas(self) -> None:
        assert puntuar_etiqueta("TIPO DE MONEDA", "Tipo de moneda") == 100.0

    def test_pregunta_parcial_puntua_alto(self) -> None:
        score = puntuar_etiqueta(
            "los comprobantes que están afectos a detracción", self.ETIQUETA_DETRACCION
        )

        assert score >= 80.0

    def test_fragmento_corto_contra_etiqueta_larga(self) -> None:
        assert puntuar_etiqueta("monto bruto valorizado", "Monto bruto valorizado") >= 90.0

    def test_fragmento_parcial_dentro_de_la_etiqueta(self) -> None:
        assert puntuar_etiqueta("fecha de emisión", "Fecha de emisión") == 100.0

    def test_texto_sin_relacion_puntua_bajo(self) -> None:
        assert puntuar_etiqueta("capital de Francia", self.ETIQUETA_DETRACCION) < 50.0

    def test_prefiere_la_etiqueta_correcta_entre_similares(self) -> None:
        consulta = "los comprobantes que están afectos a detracción"
        con_detraccion = puntuar_etiqueta(consulta, self.ETIQUETA_DETRACCION)
        con_autodetraccion = puntuar_etiqueta(consulta, self.ETIQUETA_AUTODETRACCION)

        assert con_detraccion > con_autodetraccion

    def test_prefiere_la_autodetraccion_cuando_se_pregunta_por_el_pago(self) -> None:
        consulta = "Ha realizado el pago de la autodetracción"
        con_detraccion = puntuar_etiqueta(consulta, self.ETIQUETA_DETRACCION)
        con_autodetraccion = puntuar_etiqueta(consulta, self.ETIQUETA_AUTODETRACCION)

        assert con_autodetraccion > con_detraccion
        assert con_autodetraccion == 100.0

    @pytest.mark.parametrize(("consulta", "etiqueta"), [("", "Algo"), ("Algo", ""), ("", "")])
    def test_textos_vacios_puntuan_cero(self, consulta: str, etiqueta: str) -> None:
        assert puntuar_etiqueta(consulta, etiqueta) == 0.0

    def test_las_palabras_largas_pesan_mas_que_las_cortas(self) -> None:
        """`09 §3.3`: el usuario escribe la pregunta completa, no el nombre del campo.

        "han pagado la autodetracción" no resolvía (quedaba por debajo del umbral) porque
        "pagado" no coincidía con "pago" y las palabras cortas diluían el puntaje. La cobertura
        se pondera por longitud del token y se admite la variante verbal (D38).
        """
        score = puntuar_etiqueta("han pagado la autodetracción", self.ETIQUETA_AUTODETRACCION)

        assert score >= 80.0

    def test_admite_variantes_verbales(self) -> None:
        """ "pagado" reconoce a "pago" por similitud (peso 0.7, por debajo de la coincidencia
        exacta). Con la palabra distintiva del campo la consulta supera el umbral; sola, no.
        """
        assert puntuar_etiqueta("pagado", "Pago") >= 70.0
        assert puntuar_etiqueta("pagado", "Pago") < 80.0

    def test_una_sola_palabra_generica_no_basta(self) -> None:
        """ "color" no debe parecerse a nada del formulario (caso negativo N2)."""
        assert puntuar_etiqueta("color", self.ETIQUETA_DETRACCION) < 80.0
        assert puntuar_etiqueta("color", "Detracción / Retención (%)") < 80.0


class TestOrdenarPorCoincidencia:
    """Ranking de candidatos por similitud."""

    CANDIDATOS: ClassVar[list[tuple[str, str]]] = [
        (
            "ELCOMPROBANTEQUEESTPRESENTANDO",
            "¿El comprobante que está presentando está afecta a detracción?",
        ),
        ("HAREALIZADOELPAGODELAAUTODETRA", "¿Ha realizado el pago de la autodetracción?"),
        ("ADJUNTARCONSTANCIADEPAGODELAAU", "Adjuntar constancia de pago de la autodetracción"),
        ("PROVEEDOR", "Proveedor"),
    ]

    def test_ordena_de_mayor_a_menor(self) -> None:
        resultado = ordenar_por_coincidencia(
            "afectos a detracción", self.CANDIDATOS, clave=lambda par: par[1], limite=4
        )

        scores = [score for score, _ in resultado]
        assert scores == sorted(scores, reverse=True)

    def test_elige_el_campo_de_detraccion(self) -> None:
        resultado = ordenar_por_coincidencia(
            "los comprobantes que están afectos a detracción",
            self.CANDIDATOS,
            clave=lambda par: par[1],
            limite=1,
        )

        assert resultado
        assert resultado[0][1][0] == "ELCOMPROBANTEQUEESTPRESENTANDO"

    def test_elige_el_campo_de_autodetraccion(self) -> None:
        resultado = ordenar_por_coincidencia(
            "Ha realizado el pago de la autodetracción",
            self.CANDIDATOS,
            clave=lambda par: par[1],
            limite=1,
        )

        assert resultado
        assert resultado[0][1][0] == "HAREALIZADOELPAGODELAAUTODETRA"

    def test_respeta_el_umbral(self) -> None:
        assert (
            ordenar_por_coincidencia(
                "capital de Francia", self.CANDIDATOS, clave=lambda par: par[1], umbral=80.0
            )
            == []
        )

    def test_respeta_el_limite(self) -> None:
        resultado = ordenar_por_coincidencia(
            "comprobante", self.CANDIDATOS, clave=lambda par: par[1], limite=2
        )

        assert len(resultado) <= 2
