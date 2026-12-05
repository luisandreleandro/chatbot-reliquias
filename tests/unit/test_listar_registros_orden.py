"""Pruebas unitarias del orden del listado de registros (T9.15), sin base de datos.

Fijan el mismo tipo de fallo que T9.14: la herramienta **declaraba** `orden` (`fecha_desc` /
`fecha_asc`) en su esquema, el agente lo usaba —está en la traza de un turno real pidiendo
`fecha_asc` para «el primer registro»— y la consulta ordenaba **siempre** descendente, así que
recibía el último. Se sustituye `run_query` por un doble que captura el SQL y los parámetros.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.db import formitem_repo
from app.db.formitem_repo import LISTAR, ORDEN_ASCENDENTE, ORDEN_DESCENDENTE

pytestmark = [pytest.mark.unit]


@pytest.fixture(name="consulta")
def fixture_consulta(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Captura el SQL y los parámetros que `listar_registros` envía al motor."""
    capturado: dict[str, Any] = {}

    def falso_run_query(sql: str, parametros: dict[str, Any], engine: Any = None) -> list[Any]:
        capturado["sql"] = sql
        capturado["parametros"] = parametros
        return []

    monkeypatch.setattr(formitem_repo, "run_query", falso_run_query)
    return capturado


def test_sin_orden_pide_los_mas_recientes(consulta: dict[str, Any]) -> None:
    """El comportamiento de siempre: `fecha_desc`, que es lo que espera «muéstrame los últimos»."""
    formitem_repo.listar_registros(1092, "usuario@dominio.pe")

    assert consulta["parametros"]["ascendente"] == 0


def test_el_orden_ascendente_llega_al_sql(consulta: dict[str, Any]) -> None:
    """El fallo era este: `fecha_asc` no cambiaba nada y el «primer registro» era el último."""
    formitem_repo.listar_registros(1092, "usuario@dominio.pe", orden=ORDEN_ASCENDENTE)

    assert consulta["parametros"]["ascendente"] == 1


def test_un_orden_desconocido_no_rompe_la_consulta(consulta: dict[str, Any]) -> None:
    """Ante un valor raro se mantiene lo de siempre en lugar de fallar el turno."""
    formitem_repo.listar_registros(1092, "usuario@dominio.pe", orden="lo_que_sea")

    assert consulta["parametros"]["ascendente"] == 0


def test_el_sentido_va_en_un_parametro_y_no_concatenado() -> None:
    """RF-2: la consulta es estática; el sentido se decide con el parámetro del orden."""
    assert ":ascendente" in LISTAR
    assert "CASE WHEN :ascendente = 1 THEN FechaRegistro END ASC" in LISTAR
    assert "CASE WHEN :ascendente = 0 THEN FechaRegistro END DESC" in LISTAR
    # El desempate no cambia respecto a la consulta de siempre (era `Correlativo` ascendente).
    assert LISTAR.strip().endswith("Correlativo")
    assert ORDEN_DESCENDENTE == "fecha_desc"
