"""Comparación por rango en `contar_registros_por_campo` (tools de detalle).

Cubre la parte que decide: **cuándo** se admite un operador de rango, **cómo** se traduce la fecha
del usuario a los límites UTC que ve el SQL y qué se le devuelve al agente. La aritmética de fechas
se prueba en `test_datatypes.py`; el SQL contra SQL Server, en las pruebas de integración.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from app.catalog.service import CoincidenciaCampo, FormularioInfo
from app.config import Settings
from app.db.detalle_repo import CampoCatalogo
from app.security.gate import UserContext
from app.tools.base import EstadoDeTurno, ToolContext
from app.tools.data import detalle as tool_detalle

COMPROBANTES = FormularioInfo(cod_form=1092, nombre="Registro de Comprobantes", prefijo="COM1")

VENCIMIENTO = CampoCatalogo(
    nombre_campo="FECHADEVENCIMIENTO",
    etiqueta="Fecha de vencimiento",
    tipo_dato="DATE",
    posicion="CABECERA",
    grupo="Datos del comprobante",
)
PROVEEDOR = CampoCatalogo(
    nombre_campo="PROVEEDOR",
    etiqueta="Proveedor",
    tipo_dato="TEXT",
    posicion="CABECERA",
    grupo="Datos del comprobante",
)


def _ctx() -> ToolContext:
    """Contexto de turno con un solo formulario habilitado."""
    return ToolContext(
        username="usuario@dominio.pe",
        user_context=UserContext(
            username="usuario@dominio.pe", es_aprobador=False, formularios=(COMPROBANTES,)
        ),
        settings=Settings(  # type: ignore[arg-type]
            _env_file=None,  # type: ignore[call-arg]
            JWT_KEY="clave-de-prueba",
        ),
        estado=EstadoDeTurno(cod_form=1092),
    )


def _preparar(
    monkeypatch: pytest.MonkeyPatch, campo: CampoCatalogo, *, total: int = 7
) -> dict[str, Any]:
    """Sustituye el catálogo y el repositorio; devuelve lo que se le pasó al repositorio."""
    monkeypatch.setattr(
        tool_detalle,
        "resolver_campo",
        lambda *a, **k: CoincidenciaCampo(campo=campo, score=100.0),
    )
    # El estado se resuelve contra la BD: aquí basta con que devuelva lo que le llegó.
    monkeypatch.setattr(tool_detalle, "resolver_estado", lambda ctx, cod, texto: texto.upper())
    capturado: dict[str, Any] = {}

    def fake_contar(cod_form: int, username: str, nombre: str, valor: str, **kwargs: Any) -> int:
        capturado.update(
            {
                "cod_form": cod_form,
                "campo": nombre,
                "valor": valor,
                **kwargs,
            }
        )
        return total

    monkeypatch.setattr(tool_detalle, "contar_por_valor_y_cabecera", fake_contar)
    return capturado


class TestComparacionDeFechas:
    """«¿Cuántos han vencido antes de hoy?» (el caso que pidió el equipo)."""

    async def test_antes_de_una_fecha_filtra_por_rango_no_por_igualdad(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        capturado = _preparar(monkeypatch, VENCIMIENTO)

        resultado = await tool_detalle.ContarRegistrosPorCampoTool().run(
            _ctx(),
            tool_detalle.ArgsContarPorCampo(campo="vencimiento", valor="2026-09-29", operador="<"),
        )

        assert resultado.ok
        assert capturado["valor_desde"] is None
        assert capturado["valor_hasta"] == datetime(2026, 9, 29, 5, tzinfo=UTC)
        assert capturado["valor"] == "2026-09-29"

    async def test_devuelve_el_operador_y_la_fecha_para_que_el_agente_la_diga(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _preparar(monkeypatch, VENCIMIENTO)

        resultado = await tool_detalle.ContarRegistrosPorCampoTool().run(
            _ctx(),
            tool_detalle.ArgsContarPorCampo(campo="vencimiento", valor="2026-09-29", operador="<"),
        )

        assert resultado.data["count"] == 7
        assert resultado.data["operador"] == "<"
        assert resultado.data["fecha_limite"] == "2026-09-29"
        assert resultado.texto == "7 registro(s) con Fecha de vencimiento < 29/09/2026"

    async def test_hasta_hoy_inclusive_usa_el_dia_siguiente(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        capturado = _preparar(monkeypatch, VENCIMIENTO)

        resultado = await tool_detalle.ContarRegistrosPorCampoTool().run(
            _ctx(),
            tool_detalle.ArgsContarPorCampo(campo="vencimiento", valor="2026-09-29", operador="<="),
        )

        assert resultado.ok
        assert capturado["valor_hasta"] == datetime(2026, 9, 30, 5, tzinfo=UTC)

    async def test_despues_de_una_fecha_no_acota_por_arriba(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        capturado = _preparar(monkeypatch, VENCIMIENTO)

        resultado = await tool_detalle.ContarRegistrosPorCampoTool().run(
            _ctx(),
            tool_detalle.ArgsContarPorCampo(campo="vencimiento", valor="2026-09-29", operador=">"),
        )

        assert resultado.ok
        assert capturado["valor_desde"] == datetime(2026, 9, 30, 5, tzinfo=UTC)
        assert capturado["valor_hasta"] is None

    async def test_sin_operador_la_igualdad_no_cambia(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Retrocompatible: el caso de siempre (campo = valor) sigue igual."""
        capturado = _preparar(monkeypatch, PROVEEDOR)

        resultado = await tool_detalle.ContarRegistrosPorCampoTool().run(
            _ctx(),
            tool_detalle.ArgsContarPorCampo(campo="proveedor", valor="20513338881"),
        )

        assert resultado.ok
        assert capturado["valor"] == "20513338881"
        assert capturado["valor_desde"] is None
        assert capturado["valor_hasta"] is None
        assert resultado.data["valor"] == "20513338881"
        assert "operador" not in resultado.data

    async def test_el_resto_de_filtros_de_cabecera_siguen_funcionando(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        capturado = _preparar(monkeypatch, VENCIMIENTO)

        resultado = await tool_detalle.ContarRegistrosPorCampoTool().run(
            _ctx(),
            tool_detalle.ArgsContarPorCampo(
                campo="vencimiento",
                valor="2026-09-29",
                operador="<",
                estado="RECHAZADO",
                anulado=False,
                desde="2026-01-01",
                hasta="2026-06-30",
            ),
        )

        assert resultado.ok
        # La tool pasa el booleano; el repositorio lo traduce a `SI`/`NO` (probado en integración).
        assert capturado["anulado"] is False
        assert capturado["desde"].isoformat() == "2026-01-01"
        assert capturado["estado"] == "RECHAZADO"


class TestOperadorRechazado:
    """Un rango sobre un campo que no es fecha daría un 0 engañoso: se rechaza y se explica."""

    async def test_rango_sobre_texto_falla_con_el_tipo_en_el_mensaje(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _preparar(monkeypatch, PROVEEDOR)

        resultado = await tool_detalle.ContarRegistrosPorCampoTool().run(
            _ctx(),
            tool_detalle.ArgsContarPorCampo(campo="proveedor", valor="20513338881", operador="<"),
        )

        assert not resultado.ok
        assert resultado.error is not None
        assert resultado.error.code == "ARGUMENTO_INVALIDO"
        assert "TEXT" in resultado.error.message
        assert resultado.error.suggestions

    async def test_rango_con_una_fecha_ilegible_falla_claro(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _preparar(monkeypatch, VENCIMIENTO)

        resultado = await tool_detalle.ContarRegistrosPorCampoTool().run(
            _ctx(),
            tool_detalle.ArgsContarPorCampo(
                campo="vencimiento", valor="el mes pasado", operador="<"
            ),
        )

        assert not resultado.ok
        assert resultado.error is not None
        assert resultado.error.code == "ARGUMENTO_INVALIDO"
        assert "fecha" in resultado.error.message.lower()

    def test_el_esquema_le_ofrece_los_operadores_al_modelo(self) -> None:
        """El LLM solo puede elegir entre los operadores declarados (JSON Schema estricto)."""
        esquema = tool_detalle.ArgsContarPorCampo.model_json_schema()

        assert set(esquema["properties"]["operador"]["enum"]) == {"=", "<", "<=", ">", ">="}
        assert esquema["additionalProperties"] is False


class TestIntervaloDeFechas:
    """«¿Cuántos vencen en agosto?»: rango **cerrado** de días (lo destapó el golden)."""

    async def test_el_intervalo_incluye_los_dos_extremos(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        capturado = _preparar(monkeypatch, VENCIMIENTO)

        resultado = await tool_detalle.ContarRegistrosPorCampoTool().run(
            _ctx(),
            tool_detalle.ArgsContarPorCampo(
                campo="vencimiento", valor_desde="2026-08-01", valor_hasta="2026-08-31"
            ),
        )

        assert resultado.ok
        # Desde la medianoche del 1 de agosto (hora de Lima) hasta la del 1 de septiembre.
        assert capturado["valor_desde"] == datetime(2026, 8, 1, 5, tzinfo=UTC)
        assert capturado["valor_hasta"] == datetime(2026, 9, 1, 5, tzinfo=UTC)
        assert capturado["valor"] == ""

    async def test_el_texto_dice_el_intervalo(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _preparar(monkeypatch, VENCIMIENTO)

        resultado = await tool_detalle.ContarRegistrosPorCampoTool().run(
            _ctx(),
            tool_detalle.ArgsContarPorCampo(
                campo="vencimiento", valor_desde="2026-08-01", valor_hasta="2026-08-31"
            ),
        )

        assert resultado.texto == (
            "7 registro(s) con Fecha de vencimiento desde 01/08/2026 hasta 31/08/2026"
        )
        assert resultado.data["valor_desde"] == "2026-08-01"
        assert resultado.data["valor_hasta"] == "2026-08-31"

    async def test_un_solo_extremo_tambien_vale(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """«¿Cuántos vencen de aquí en adelante?»: solo `valor_desde`."""
        capturado = _preparar(monkeypatch, VENCIMIENTO)

        resultado = await tool_detalle.ContarRegistrosPorCampoTool().run(
            _ctx(),
            tool_detalle.ArgsContarPorCampo(campo="vencimiento", valor_desde="2026-08-01"),
        )

        assert resultado.ok
        assert capturado["valor_desde"] == datetime(2026, 8, 1, 5, tzinfo=UTC)
        assert capturado["valor_hasta"] is None
        assert "desde 01/08/2026" in resultado.texto

    async def test_intervalo_y_operador_a_la_vez_se_rechaza(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _preparar(monkeypatch, VENCIMIENTO)

        resultado = await tool_detalle.ContarRegistrosPorCampoTool().run(
            _ctx(),
            tool_detalle.ArgsContarPorCampo(
                campo="vencimiento",
                valor="2026-08-01",
                operador="<",
                valor_hasta="2026-08-31",
            ),
        )

        assert not resultado.ok
        assert resultado.error is not None
        assert resultado.error.code == "ARGUMENTO_INVALIDO"
        assert "intervalo" in resultado.error.message

    async def test_intervalo_sobre_texto_se_rechaza_con_el_tipo(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _preparar(monkeypatch, PROVEEDOR)

        resultado = await tool_detalle.ContarRegistrosPorCampoTool().run(
            _ctx(),
            tool_detalle.ArgsContarPorCampo(
                campo="proveedor", valor_desde="2026-08-01", valor_hasta="2026-08-31"
            ),
        )

        assert not resultado.ok
        assert resultado.error is not None
        assert resultado.error.code == "ARGUMENTO_INVALIDO"
        assert "TEXT" in resultado.error.message

    async def test_una_fecha_ilegible_en_el_intervalo_falla_claro(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _preparar(monkeypatch, VENCIMIENTO)

        resultado = await tool_detalle.ContarRegistrosPorCampoTool().run(
            _ctx(),
            tool_detalle.ArgsContarPorCampo(campo="vencimiento", valor_desde="el mes pasado"),
        )

        assert not resultado.ok
        assert resultado.error is not None
        assert resultado.error.code == "ARGUMENTO_INVALIDO"

    async def test_sin_valor_ni_intervalo_lo_explica(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """El valor dejó de ser obligatorio en el esquema: el error tiene que enseñar qué falta."""
        _preparar(monkeypatch, PROVEEDOR)

        resultado = await tool_detalle.ContarRegistrosPorCampoTool().run(
            _ctx(), tool_detalle.ArgsContarPorCampo(campo="proveedor")
        )

        assert not resultado.ok
        assert resultado.error is not None
        assert resultado.error.code == "ARGUMENTO_INVALIDO"
        assert "valor" in resultado.error.message


class TestSqlDelRango:
    """El SQL del rango tiene que descartar los valores **sin dato**.

    En SQL Server `TRY_CAST('' AS DATETIME)` **no** es `NULL`, es `1900-01-01` (la «fecha cero»),
    así que un registro sin fecha entraría en cualquier rango y se contaría como vencido. Pasó de
    verdad: lo destapó la prueba de integración que recalcula el conteo en Python en lugar de
    confiar en el mismo SQL.
    """

    def test_excluye_los_valores_sin_dato(self) -> None:
        from app.db.detalle_repo import CONTAR_POR_VALOR_Y_CABECERA

        assert "NOT IN ('', 'null', 'none', 'nan', '-')" in CONTAR_POR_VALOR_Y_CABECERA

    def test_compara_instantes_con_los_dos_limites(self) -> None:
        from app.db.detalle_repo import CONTAR_POR_VALOR_Y_CABECERA

        assert "TRY_CAST(Valor AS DATETIME) >= :valor_desde" in CONTAR_POR_VALOR_Y_CABECERA
        assert "TRY_CAST(Valor AS DATETIME) < :valor_hasta" in CONTAR_POR_VALOR_Y_CABECERA

    def test_sin_limites_se_sigue_comparando_por_igualdad(self) -> None:
        from app.db.detalle_repo import CONTAR_POR_VALOR_Y_CABECERA

        assert "Valor = :valor" in CONTAR_POR_VALOR_Y_CABECERA
