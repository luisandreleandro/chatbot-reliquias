"""Pruebas unitarias de las utilidades de las tools de datos (T3.2).

Cubren las reglas que **deciden** qué se puede consultar, sin tocar SQL Server: el alcance del
formulario, el mensaje cuando el usuario no tiene registros visibles (D37) y la validación de
fechas y límites. Se sustituyen el catálogo y los repositorios por dobles.
"""

from __future__ import annotations

from datetime import date

import pytest

from app.catalog.service import FormularioInfo
from app.config import Settings
from app.db.detalle_repo import CampoCatalogo, ValorDeLista
from app.security.gate import UserContext
from app.tools.base import EstadoDeTurno, ToolContext
from app.tools.data import _comun
from app.tools.data._comun import (
    CODIGO_CAMPO_NO_RECONOCIDO,
    CODIGO_FORMULARIO_INDETERMINADO,
    CODIGO_FORMULARIO_NO_HABILITADO,
    CODIGO_SIN_REGISTROS_VISIBLES,
    CODIGO_VALOR_NO_VALIDO,
    FalloDeTool,
    a_fecha,
    exigir_formulario,
    limite_seguro,
    parametro_de_cabecera,
    resolver_campo,
    resolver_valor,
)

CAMPOS = (
    CampoCatalogo(
        nombre_campo="IMPORTE",
        etiqueta="Importe",
        tipo_dato="NUMERIC",
        posicion="CABECERA",
        grupo="Datos del comprobante",
    ),
    CampoCatalogo(
        nombre_campo="TIPODEMONEDA",
        etiqueta="Tipo de moneda",
        tipo_dato="TEXT",
        posicion="CABECERA",
        grupo="Datos del comprobante",
        tiene_lista=True,
    ),
)

VALORES = {
    "TIPODEMONEDA": (
        ValorDeLista(codigo="USD", mostrado="Dólares americanos (USD)"),
        ValorDeLista(codigo="PEN", mostrado="Soles (PEN)"),
    )
}


def _ctx(*, formularios: tuple[FormularioInfo, ...], cod_form: int | None = None) -> ToolContext:
    settings = Settings(  # type: ignore[arg-type]
        _env_file=None,  # type: ignore[call-arg]
        JWT_KEY="clave",
        MAX_ROWS="5",
    )
    return ToolContext(
        username="usuario@dominio.pe",
        user_context=UserContext(
            username="usuario@dominio.pe", es_aprobador=False, formularios=formularios
        ),
        settings=settings,
        estado=EstadoDeTurno(cod_form=cod_form),
    )


COMPROBANTES = FormularioInfo(cod_form=1092, nombre="Registro de Comprobantes", prefijo="COM1")
CHECKLIST = FormularioInfo(cod_form=1121, nombre="Checklist de Cumplimiento", prefijo="CHV")


class TestAlcanceDelFormulario:
    """El `cod_form` que propone el LLM siempre se valida contra los del usuario."""

    def test_formulario_habilitado(self) -> None:
        ctx = _ctx(formularios=(COMPROBANTES,))

        assert exigir_formulario(ctx, cod_form=1092).cod_form == 1092

    def test_formulario_no_habilitado_lista_los_que_si_tiene(self) -> None:
        ctx = _ctx(formularios=(COMPROBANTES,))

        with pytest.raises(FalloDeTool) as excinfo:
            exigir_formulario(ctx, cod_form=1116)

        assert excinfo.value.codigo == CODIGO_FORMULARIO_NO_HABILITADO
        assert any("1092" in sugerencia for sugerencia in excinfo.value.sugerencias)

    def test_alvarios_formularios_sin_indicar_cual_pide_aclaracion(self) -> None:
        ctx = _ctx(formularios=(COMPROBANTES, CHECKLIST))

        with pytest.raises(FalloDeTool) as excinfo:
            exigir_formulario(ctx)

        assert excinfo.value.codigo == CODIGO_FORMULARIO_INDETERMINADO
        assert len(excinfo.value.sugerencias) == 2

    def test_con_un_solo_formulario_no_hace_falta_indicarlo(self) -> None:
        ctx = _ctx(formularios=(CHECKLIST,))

        assert exigir_formulario(ctx).cod_form == 1121

    def test_usa_el_formulario_del_turno(self) -> None:
        """El cliente fija el formulario activo; el turno no debe volver a preguntarlo."""
        ctx = _ctx(formularios=(COMPROBANTES, CHECKLIST), cod_form=1121)

        assert exigir_formulario(ctx).cod_form == 1121


class TestSinRegistrosVisibles:
    """D37: sin registros visibles el catálogo está vacío y hay que explicarlo, no confundirlo."""

    def test_el_mensaje_habla_de_registros_no_de_formulario_vacio(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(_comun, "campos_de_formulario", lambda *a, **k: [])
        ctx = _ctx(formularios=(COMPROBANTES,))

        with pytest.raises(FalloDeTool) as excinfo:
            resolver_campo(ctx, 1092, "importe")

        assert excinfo.value.codigo == CODIGO_SIN_REGISTROS_VISIBLES
        assert "no tienes registros accesibles" in excinfo.value.mensaje.lower()


class TestResolverCampo:
    """Resolución exacta primero, difusa después, sugerencias si no hay nada."""

    def _catalogo(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(_comun, "campos_de_formulario", lambda *a, **k: list(CAMPOS))
        monkeypatch.setattr(
            _comun,
            "valores_de_lista_de_campo",
            lambda cod, user, campo, **k: list(VALORES.get(campo, ())),
        )

    def test_coincidencia_exacta_por_nombre_de_campo(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._catalogo(monkeypatch)
        ctx = _ctx(formularios=(COMPROBANTES,))

        coincidencia = resolver_campo(ctx, 1092, "importe")

        assert coincidencia.campo.nombre_campo == "IMPORTE"
        assert coincidencia.score == 100.0

    def test_la_coincidencia_exacta_incluye_los_valores_de_lista(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._catalogo(monkeypatch)
        ctx = _ctx(formularios=(COMPROBANTES,))

        coincidencia = resolver_campo(ctx, 1092, "TIPODEMONEDA")

        assert [v.mostrado for v in coincidencia.valores_lista] == [
            "Dólares americanos (USD)",
            "Soles (PEN)",
        ]

    def test_campo_desconocido_sugiere_alternativas(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._catalogo(monkeypatch)
        monkeypatch.setattr(_comun, "buscar_campo", lambda *a, **k: [])
        ctx = _ctx(formularios=(COMPROBANTES,))

        with pytest.raises(FalloDeTool) as excinfo:
            resolver_campo(ctx, 1092, "color")

        assert excinfo.value.codigo == CODIGO_CAMPO_NO_RECONOCIDO


class TestResolverValor:
    """RF-20: se filtra por el **valor mostrado**, nunca por el código."""

    def test_texto_libre_se_usa_tal_cual(self) -> None:
        ctx = _ctx(formularios=(COMPROBANTES,))

        assert resolver_valor(ctx, 1092, CAMPOS[0], " 20513338881 ") == "20513338881"

    def test_valor_de_lista_se_traduce_al_mostrado(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            _comun,
            "resolver_valor_de_lista",
            lambda *a, **k: ValorDeLista(codigo="USD", mostrado="Dólares americanos (USD)"),
        )
        ctx = _ctx(formularios=(COMPROBANTES,))

        assert resolver_valor(ctx, 1092, CAMPOS[1], "dólares") == "Dólares americanos (USD)"

    def test_valor_invalido_devuelve_las_opciones(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(_comun, "resolver_valor_de_lista", lambda *a, **k: None)
        monkeypatch.setattr(
            _comun,
            "valores_de_lista_de_campo",
            lambda *a, **k: list(VALORES["TIPODEMONEDA"]),
        )
        ctx = _ctx(formularios=(COMPROBANTES,))

        with pytest.raises(FalloDeTool) as excinfo:
            resolver_valor(ctx, 1092, CAMPOS[1], "pesos mexicanos")

        assert excinfo.value.codigo == CODIGO_VALOR_NO_VALIDO
        assert "Dólares americanos (USD)" in excinfo.value.sugerencias


class TestFechasYLimites:
    """Validación de fechas y tope de filas."""

    @pytest.mark.parametrize(
        ("valor", "esperado"),
        [
            ("2026-08-01", date(2026, 8, 1)),
            ("01/08/2026", date(2026, 8, 1)),
            ("", None),
            (None, None),
        ],
    )
    def test_formatos_de_fecha(self, valor: str | None, esperado: date | None) -> None:
        assert a_fecha(valor) == esperado

    def test_fecha_imposible(self) -> None:
        with pytest.raises(FalloDeTool) as excinfo:
            a_fecha("el mes pasado")

        assert excinfo.value.codigo == "ARGUMENTO_INVALIDO"

    def test_el_limite_nunca_supera_max_rows(self) -> None:
        """`MAX_ROWS` es un tope duro del servidor; el LLM no puede pedir más."""
        ctx = _ctx(formularios=(COMPROBANTES,))

        assert limite_seguro(ctx, 1000) == 5
        assert limite_seguro(ctx, 2) == 2
        assert limite_seguro(ctx, None) == 5
        assert limite_seguro(ctx, -3) == 5


class TestConceptosDeCabecera:
    """Un dato de cabecera no es un campo del detalle (T9.13)."""

    @pytest.mark.parametrize(
        ("texto", "parametro"),
        [
            ("ESTADO", "estado"),
            ("estado", "estado"),
            ("Estado del comprobante", "estado"),
            ("anulado", "anulado"),
            ("finalizados", "finalizado"),
            ("creador", "creador"),
            ("creado por", "creador"),
            ("desde", "desde"),
            ("mes de registro", "desde"),
        ],
    )
    def test_detecta_los_conceptos_de_cabecera(self, texto: str, parametro: str) -> None:
        assert parametro_de_cabecera(texto) == parametro

    @pytest.mark.parametrize(
        "texto",
        ["ESTADODECONTRIBUYENTESUNAT", "Estado de contribuyente SUNAT", "proveedor", "moneda"],
    )
    def test_no_confunde_campos_del_detalle(self, texto: str) -> None:
        """Un campo del detalle que contiene una palabra parecida **no** es cabecera."""
        assert parametro_de_cabecera(texto) is None
