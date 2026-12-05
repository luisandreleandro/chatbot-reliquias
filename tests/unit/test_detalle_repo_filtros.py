"""Pruebas unitarias de la traducción de condiciones adicionales del detalle (T9.9).

`_parametros_de_filtros` es la pieza que convierte las condiciones sobre otros campos en los
parámetros `fN_campo`/`fN_valor` del SQL **estático**: se prueba sin base de datos, porque lo que
fija es la forma de los parámetros —se envían siempre los `MAX_FILTROS` juegos, nulos los que no se
usan— y el rechazo de las condiciones de más.
"""

from __future__ import annotations

import pytest

from app.db.detalle_repo import MAX_FILTROS, FiltroCampo, _parametros_de_filtros

pytestmark = [pytest.mark.unit]


def test_sin_condiciones_todos_los_parametros_van_nulos() -> None:
    parametros = _parametros_de_filtros()

    assert len(parametros) == MAX_FILTROS * 2
    assert set(parametros.values()) == {None}


def test_las_condiciones_se_numeran_en_orden() -> None:
    parametros = _parametros_de_filtros([FiltroCampo("A", "1"), FiltroCampo("B", "2")])

    assert parametros["f1_campo"] == "A"
    assert parametros["f1_valor"] == "1"
    assert parametros["f2_campo"] == "B"
    assert parametros["f2_valor"] == "2"
    assert parametros["f3_campo"] is None
    assert parametros["f3_valor"] is None


def test_mas_condiciones_de_las_declaradas_es_un_error() -> None:
    de_mas = [FiltroCampo(f"C{n}", str(n)) for n in range(MAX_FILTROS + 1)]

    with pytest.raises(ValueError, match=str(MAX_FILTROS)):
        _parametros_de_filtros(de_mas)
