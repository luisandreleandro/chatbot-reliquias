"""Pruebas unitarias del ranking con filtros (T9.14), sin base de datos.

Fijan lo que estaba mal: el modo de **conteo** de `agrupar_registros` resolvía los `filtros` —y los
mostraba en su respuesta— pero la consulta salía sin ellos, así que devolvía el ranking de **todo**
el formulario con la etiqueta del filtro puesta (medido: un proveedor con 2 comprobantes respondía
con las cifras de los 426).

Se sustituye `run_query` por un doble que captura el SQL y los parámetros: es la forma de
comprobar, sin base de datos, **qué consulta se elige** y **qué parámetros viajan**.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.db import detalle_repo
from app.db.detalle_repo import (
    AGRUPAR_POR_VALOR,
    AGRUPAR_POR_VALOR_FILTRADO,
    MAX_FILTROS,
    FiltroCampo,
)

pytestmark = [pytest.mark.unit]


@pytest.fixture(name="consulta")
def fixture_consulta(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Captura el SQL y los parámetros que `agrupar_por_valor` envía al motor."""
    capturado: dict[str, Any] = {}

    def falso_run_query(sql: str, parametros: dict[str, Any], engine: Any = None) -> list[Any]:
        capturado["sql"] = sql
        capturado["parametros"] = parametros
        return []

    monkeypatch.setattr(detalle_repo, "run_query", falso_run_query)
    return capturado


def test_sin_filtros_usa_la_consulta_de_siempre(consulta: dict[str, Any]) -> None:
    """Sin filtros no se paga el pivote: el ranking por conteo de D66 sigue igual (rendimiento)."""
    detalle_repo.agrupar_por_valor(1092, "usuario@dominio.pe", "TIPODEMONEDA")

    assert consulta["sql"] is AGRUPAR_POR_VALOR
    assert "f1_campo" not in consulta["parametros"]


def test_con_filtros_usa_la_variante_filtrada_y_los_envia(consulta: dict[str, Any]) -> None:
    """El fallo era exactamente este: los filtros se resolvían y no viajaban a la consulta."""
    detalle_repo.agrupar_por_valor(
        1092,
        "usuario@dominio.pe",
        "TIPODEMONEDA",
        filtros=[FiltroCampo("PROVEEDOR", "CONTRATOS MINEROS E INVERSIONES SAC")],
    )

    assert consulta["sql"] is AGRUPAR_POR_VALOR_FILTRADO
    assert consulta["parametros"]["f1_campo"] == "PROVEEDOR"
    assert consulta["parametros"]["f1_valor"] == "CONTRATOS MINEROS E INVERSIONES SAC"
    assert consulta["parametros"]["f2_campo"] is None, "los huecos van nulos (SQL estático)"
    assert consulta["parametros"]["f3_campo"] is None


def test_se_admiten_los_mismos_filtros_que_en_el_resto_de_las_tools(
    consulta: dict[str, Any],
) -> None:
    de_mas = [FiltroCampo(f"C{n}", str(n)) for n in range(MAX_FILTROS + 1)]

    with pytest.raises(ValueError, match=str(MAX_FILTROS)):
        detalle_repo.agrupar_por_valor(1092, "usuario@dominio.pe", "TIPODEMONEDA", filtros=de_mas)


def test_el_ranking_sigue_siendo_por_registros(consulta: dict[str, Any]) -> None:
    """La agregación la hace SQL: nunca se cuentan filas del detalle (D28)."""
    detalle_repo.agrupar_por_valor(
        1092,
        "usuario@dominio.pe",
        "TIPODEMONEDA",
        filtros=[FiltroCampo("PROVEEDOR", "X")],
    )

    assert "COUNT(DISTINCT cab.Correlativo)" in consulta["sql"]
    assert "GROUP BY CodItem" in consulta["sql"], "el pivote deja una fila por registro"
