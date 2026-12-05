"""Pruebas unitarias del puntaje de `buscar_campo` (D38).

El catálogo real necesita SQL Server, así que aquí se sustituye por un catálogo de mentira: lo
que se comprueba es **la regla de puntuación**, que es lo que se rompió con datos reales.

Contexto del fallo (2026-09-29): con el catálogo del formulario 1092, la consulta «detracción»
devolvía `INDICACIONES` como mejor candidato, porque su **grupo** se llama «Datos de la
detracción»; y «han pagado la autodetracción» empataba entre *¿Ha realizado el pago de la
autodetracción?* y *Adjuntar constancia de pago…*, ganando el segundo por orden alfabético.
"""

from __future__ import annotations

import pytest

from app.catalog import normalize as norm
from app.catalog import service
from app.db.detalle_repo import CampoCatalogo, ValorDeLista

# Catálogo reducido del formulario 1092 con los campos que participaron en el fallo.
CAMPOS: tuple[CampoCatalogo, ...] = (
    CampoCatalogo(
        nombre_campo="INDICACIONES",
        etiqueta="Indicaciones",
        tipo_dato="TEXT",
        posicion="CABECERA",
        grupo="Datos de la detracción",
    ),
    CampoCatalogo(
        nombre_campo="DETRACCINRETENCIN",
        etiqueta="Detracción / Retención (%)",
        tipo_dato="NUMERIC",
        posicion="CABECERA",
        grupo="Datos de comprobante",
    ),
    CampoCatalogo(
        nombre_campo="HAREALIZADOELPAGODELAAUTODETRA",
        etiqueta="¿Ha realizado el pago de la autodetracción?",
        tipo_dato="TEXT",
        posicion="CABECERA",
        grupo="Datos de la detracción",
        tiene_lista=True,
    ),
    CampoCatalogo(
        nombre_campo="ADJUNTARCONSTANCIADEPAGODELAAU",
        etiqueta="Adjuntar constancia de pago de autodetracción (opcional)",
        tipo_dato="FILE",
        posicion="CABECERA",
        grupo="Datos de la detracción",
    ),
    CampoCatalogo(
        nombre_campo="TIPODEMONEDA",
        etiqueta="Tipo de moneda",
        tipo_dato="TEXT",
        posicion="CABECERA",
        grupo="Datos del comprobante",
        tiene_lista=True,
    ),
    CampoCatalogo(
        nombre_campo="TIPODECOMPROBANTE",
        etiqueta="Tipo de comprobante",
        tipo_dato="TEXT",
        posicion="CABECERA",
        grupo="Datos del comprobante",
        tiene_lista=True,
    ),
)

VALORES: dict[str, tuple[ValorDeLista, ...]] = {
    "HAREALIZADOELPAGODELAAUTODETRA": (ValorDeLista(codigo="SI", mostrado="Sí"),),
    "TIPODEMONEDA": (
        ValorDeLista(codigo="USD", mostrado="Dólares americanos (USD)"),
        ValorDeLista(codigo="PEN", mostrado="Soles (PEN)"),
    ),
}


@pytest.fixture(autouse=True)
def _catalogo_de_mentira(monkeypatch: pytest.MonkeyPatch) -> None:
    """Sustituye el catálogo de SQL Server por el de prueba."""

    def campos(cod_form: int, username: str, **_: object) -> list[CampoCatalogo]:
        return list(CAMPOS)

    def valores(cod_form: int, username: str, campo: str, **_: object) -> list[ValorDeLista]:
        return list(VALORES.get(campo, ()))

    monkeypatch.setattr(service, "campos_de_formulario", campos)
    monkeypatch.setattr(service, "valores_de_lista_de_campo", valores)


def _mejor(texto: str) -> tuple[float, str]:
    """Mejor coincidencia para `texto` con el catálogo de prueba."""
    coincidencias = service.buscar_campo("usuario@dominio.pe", texto, cod_form=1092, limite=3)
    mejor = coincidencias[0]
    return mejor.score, mejor.campo.nombre_campo


class TestLaEtiquetaPesaMasQueElGrupo:
    """El grupo es contexto; la etiqueta es el campo."""

    def test_un_grupo_que_menciona_el_tema_no_gana_al_campo_que_lo_pregunta(self) -> None:
        """«detracción» debe ir a *Detracción / Retención (%)*, no a *Indicaciones*."""
        _, campo = _mejor("detracción")

        assert campo == "DETRACCINRETENCIN"

    def test_ind_indicaciones_no_aparece_como_sugerencia_principal(self) -> None:
        coincidencias = service.buscar_campo(
            "usuario@dominio.pe", "detracción", cod_form=1092, limite=3
        )

        assert coincidencias[0].campo.nombre_campo != "INDICACIONES"

    def test_buscar_por_el_nombre_del_grupo_sigue_encontrando_campos(self) -> None:
        """Amortiguar el grupo no es ignorarlo: si el usuario nombra la sección, se encuentra."""
        mejor = service.buscar_campo(
            "usuario@dominio.pe", "datos de la detracción", cod_form=1092, limite=1
        )

        assert mejor and mejor[0].campo.grupo == "Datos de la detracción"

    def test_si_no_hay_etiqueta_que_coincida_el_grupo_sirve_de_pista(self) -> None:
        """Amortiguado no es ignorado: el grupo aún puede puntuar si nada más lo hace."""
        score_grupo = service.puntuar_etiqueta("datos de la detracción", "Datos de la detracción")

        assert score_grupo == 100.0


class TestElValorDeListaPesaMenos:
    """Coincidir con un valor mostrado («dólares») sigue sirviendo, pero con menos peso."""

    def test_encuentra_el_campo_por_su_valor_mostrado(self) -> None:
        _, campo = _mejor("dólares")

        assert campo == "TIPODEMONEDA"

    def test_los_soles_tambien(self) -> None:
        _, campo = _mejor("soles")

        assert campo == "TIPODEMONEDA"


class TestEmpates:
    """A igual puntaje gana la etiqueta más específica (más corta)."""

    def test_gana_la_etiqueta_mas_corta_entre_casi_iguales(self) -> None:
        """«han pagado la autodetracción» → *¿Ha realizado el pago de la autodetracción?*"""
        _, campo = _mejor("han pagado la autodetracción")

        assert campo == "HAREALIZADOELPAGODELAAUTODETRA"

    def test_la_alternativa_plausible_queda_en_sugerencias(self) -> None:
        coincidencias = service.buscar_campo(
            "usuario@dominio.pe", "han pagado la autodetracción", cod_form=1092, limite=3
        )
        nombres = [c.campo.nombre_campo for c in coincidencias]

        assert "ADJUNTARCONSTANCIADEPAGODELAAU" in nombres, "el LLM debe poder pedir aclaración"


class TestNombreSinConectores:
    """El nombre del campo se escribe muchas veces como identificador (`TIPOCOMPROBANTE`).

    Verificado con el modelo nuevo: al filtrar pidió `TIPOCOMPROBANTE` en lugar de
    `TIPODECOMPROBANTE` y la herramienta rechazaba el filtro («campo no reconocido»), gastando el
    turno. La comparación sin conectores lo resuelve.
    """

    @pytest.mark.parametrize("texto", ["TIPOCOMPROBANTE", "tipocomprobante", "tipoComprobante"])
    def test_resuelve_el_nombre_sin_el_conector(self, texto: str) -> None:
        _, campo = _mejor(texto)

        assert campo == "TIPODECOMPROBANTE"

    def test_la_coincidencia_compacta_no_admite_textos_cortos(self) -> None:
        """Un texto corto podría colarse como fragmento de una etiqueta larga."""
        assert norm.puntuar_etiqueta("moneda", "Tipo de moneda TIPODEMONEDA") > 0
        assert norm.puntuar_etiqueta("corta", "Tipo de comprobante TIPODECOMPROBANTE") < 60


class TestCasosNegativos:
    """Lo que no debe resolver (el agente pregunta en vez de inventar)."""

    @pytest.mark.parametrize("texto", ["color", "capital de Francia", "escríbeme un poema"])
    def test_no_resuelve_campos_ajenos_al_formulario(self, texto: str) -> None:
        assert service.buscar_campo("usuario@dominio.pe", texto, cod_form=1092, limite=3) == []

    def test_respeta_el_limite_de_sugerencias(self) -> None:
        coincidencias = service.buscar_campo(
            "usuario@dominio.pe", "detracción", cod_form=1092, limite=1
        )

        assert len(coincidencias) == 1
