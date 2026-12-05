"""El esquema que anuncia una tool tiene que leerse en alguna parte (T9.15, D85).

Sale de la auditoría que pidió D84. Dos fallos del mismo tipo en dos días (`filtros` en el modo de
conteo de `agrupar_registros` y `orden` en `listar_registros`) tienen una primera mitad que **sí**
se puede automatizar: un argumento **declarado y que nadie lee**. Aquí se comprueba eso, para las 18
herramientas que había en T9.15 (hoy 19, con `crear_grafico`), sobre el texto de su módulo.

**Lo que esta prueba NO cubre, y conviene decirlo:** que el argumento, además de leerse, **llegue a
la consulta**. Ese es el caso de `filtros`/`agrupar_registros`, que se leía (para describirlo en la
respuesta) y no se pasaba al SQL. Esa mitad se cierra con pruebas que capturan el SQL y los
parámetros que viajan al motor (`test_agrupacion_filtros.py`, `test_listar_registros_orden.py`) y
con la integración que recalcula la verdad.
"""

from __future__ import annotations

import inspect
import pathlib
import re

import pytest

from app.config import get_settings
from app.tools.registry import construir_registro

pytestmark = [pytest.mark.unit]

#: Campos que no se leen como `args.<x>` porque se pasan por las utilidades de `_comun`.
GENERICOS = {"cod_form"}


@pytest.fixture(name="herramientas", scope="module")
def fixture_herramientas() -> list[tuple[str, type, pathlib.Path]]:
    """Tripleta `(nombre, args_model, fuente del módulo)` por cada tool registrada."""
    registro = construir_registro(get_settings())
    return [
        (nombre, tool.args_model, pathlib.Path(inspect.getfile(type(tool))))
        for nombre, tool in sorted(registro._tools.items())
    ]


#: Las 16 tools de datos de `02 §5`: si se añade una, esta auditoría la recoge sola.
HERRAMIENTAS_DE_DATOS = {
    "agregar_campo_numerico",
    "agrupar_registros",
    "buscar_campo",
    "calcular_entre_campos",
    "contenido_registro",
    "contar_checklist",
    "contar_registros",
    "contar_registros_estado",
    "contar_registros_por_campo",
    "detalle_registro",
    "estado_registro",
    "extremo_campo_numerico",
    "listar_formularios",
    "listar_por_campo",
    "listar_registros",
    "obtener_valor_campo",
}


def test_estan_las_herramientas_de_datos(
    herramientas: list[tuple[str, type, pathlib.Path]],
) -> None:
    """Si se añade una tool, esta auditoría la incluye sola (no hay lista que mantener)."""
    assert {nombre for nombre, _, _ in herramientas} >= HERRAMIENTAS_DE_DATOS


def test_todos_los_argumentos_declarados_se_leen(
    herramientas: list[tuple[str, type, pathlib.Path]],
) -> None:
    """Un argumento que el esquema ofrece y el código no lee es una promesa incumplida.

    El modelo ve el esquema y lo usa —`orden='fecha_asc'` aparece en la traza real de un turno—,
    así que el argumento tiene que servir para algo o no existir.
    """
    sin_leer: dict[str, list[str]] = {}
    for nombre, args_model, ruta in herramientas:
        fuente = ruta.read_text(encoding="utf-8")
        pendientes = [
            campo
            for campo in args_model.model_fields
            if campo not in GENERICOS and not re.search(rf"\bargs\.{campo}\b", fuente)
        ]
        if pendientes:
            sin_leer[nombre] = pendientes

    assert not sin_leer, f"argumentos declarados que nadie lee: {sin_leer}"
