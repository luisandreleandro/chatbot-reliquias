"""Auditoría permanente de las consultas y sus parámetros (cierre de la deuda de D84/D85).

Dos fallos reales del mismo día justifican esta prueba:

* **D84 (T9.14)**: `agrupar_registros` resolvía y **mostraba** los filtros, pero el SQL del modo de
  conteo no los recibía. El parámetro se quedaba en el último metro.
* **D85 (T9.15)**: `listar_registros` anunciaba `orden` al modelo y la consulta lo ignoraba.
* Y un tercero, que costó un error de ejecución al escribir el `ORDER BY` por parámetro: **un
  `:nombre` dentro de un comentario `--` del SQL** —SQLAlchemy lo cuenta como marcador y el driver
  no—, así que la consulta revienta («19 parameter markers, but 20 parameters were supplied»).

Lo que se comprueba, para **todas** las funciones de `app/db` que consultan SQL Server:

1. Que el SQL enviado y el diccionario de parámetros **encajen en las dos direcciones**: un marcador
   sin parámetro (error de driver) y un parámetro que el SQL no usa (también error) son los dos
   fallos posibles.
2. Que ningún comentario del SQL contenga un nombre de parámetro.
3. Que no aparezca una función nueva que consulte y se quede sin auditar.

`run_query` se sustituye por un doble que captura y devuelve una fila que responde a cualquier
columna, para que la función recorra su camino completo (con dos consultas, por ejemplo) sin base
de datos. Es la mitad del «¿llega a la consulta?» que se puede automatizar; **la otra mitad —que el
argumento se lea del esquema— la vigila `test_tools_argumentos_leidos.py`**.
"""

from __future__ import annotations

import ast
import importlib
import pathlib
import re
from collections.abc import Callable
from datetime import date
from typing import Any

import pytest

from app.db import detalle_repo, formitem_repo
from app.db.detalle_repo import FiltroCampo
from app.db.formitem_repo import FiltroRegistros

pytestmark = [pytest.mark.unit]

USUARIO = "auditoria@dominio.pe"
MODULOS = ("app.db.detalle_repo", "app.db.formitem_repo")
#: Marcadores `:nombre` de una consulta.
MARCADOR = re.compile(r":([a-zA-Z_]\w*)")


class FilaDeRespuesta(dict):  # type: ignore[type-arg]
    """Fila de respuesta del doble: cualquier columna que se pida vale `1` (nunca `None`).

    Así la función auditada sigue su camino (un `total` mayor que cero hace que `contar_registros`
    ejecute también su segunda consulta) sin montar una fila real por caso.
    """

    def __missing__(self, clave: str) -> int:
        return 1


#: (nombre, módulo, llamada). Cada caso ejercita una función con sus argumentos completos, para que
#: se capturen **todas** sus variantes de SQL (con y sin filtros, ascendente y descendente…).
CASOS: list[tuple[str, Any, Callable[[], object]]] = [
    ("listar_campos", detalle_repo, lambda: detalle_repo.listar_campos(1092, USUARIO)),
    (
        "listar_valores_de_lista",
        detalle_repo,
        lambda: detalle_repo.listar_valores_de_lista(1092, USUARIO, "TIPODECOMPROBANTE"),
    ),
    (
        "moneda_del_registro",
        detalle_repo,
        lambda: detalle_repo.moneda_del_registro(1092, USUARIO, "COM1000000011"),
    ),
    (
        "obtener_valor_campo",
        detalle_repo,
        lambda: detalle_repo.obtener_valor_campo(1092, USUARIO, "COM1000000011", "IMPORTE"),
    ),
    (
        "listar_campos_del_registro",
        detalle_repo,
        lambda: detalle_repo.listar_campos_del_registro(1092, USUARIO, "COM1000000011", limite=10),
    ),
    (
        "contar_por_valor_campo",
        detalle_repo,
        lambda: detalle_repo.contar_por_valor_campo(1092, USUARIO, "IMPORTE", "100"),
    ),
    (
        "contar_checklist",
        detalle_repo,
        lambda: detalle_repo.contar_checklist(
            1121, USUARIO, "CUMPLE", correlativo="CHV0000000001", seccion="SECCION"
        ),
    ),
    (
        "contar_checklist_por_seccion",
        detalle_repo,
        lambda: detalle_repo.contar_checklist_por_seccion(
            1121, USUARIO, correlativo="CHV0000000001"
        ),
    ),
    (
        "agregar_campo_numerico (sin filtros)",
        detalle_repo,
        lambda: detalle_repo.agregar_campo_numerico(
            1092, USUARIO, "IMPORTE", "SUM", desde=date(2026, 1, 1), hasta=date(2026, 12, 31)
        ),
    ),
    (
        "agregar_campo_numerico (con filtros)",
        detalle_repo,
        lambda: detalle_repo.agregar_campo_numerico(
            1092,
            USUARIO,
            "IMPORTE",
            "SUM",
            filtros=[FiltroCampo("TIPODEMONEDA", "Soles (S/)")],
        ),
    ),
    (
        "campos_con_el_valor",
        detalle_repo,
        lambda: detalle_repo.campos_con_el_valor(1092, USUARIO, "ACEPTADO"),
    ),
    (
        "valores_del_campo",
        detalle_repo,
        lambda: detalle_repo.valores_del_campo(1092, USUARIO, "TIPODEMONEDA"),
    ),
    (
        "contar_por_valor_y_cabecera (solo la condición)",
        detalle_repo,
        lambda: detalle_repo.contar_por_valor_y_cabecera(
            1092, USUARIO, "RESPUESTADEVALIDEZCPESUNAT", "ACEPTADO"
        ),
    ),
    (
        "contar_por_valor_y_cabecera (cabecera, rango y filtros)",
        detalle_repo,
        lambda: detalle_repo.contar_por_valor_y_cabecera(
            1092,
            USUARIO,
            "HAREALIZADOELPAGODELAAUTODETRA",
            "NO",
            valor_desde=date(2026, 8, 1),
            valor_hasta=date(2026, 8, 31),
            estado="RECHAZADO",
            anulado=False,
            finalizado=True,
            desde=date(2026, 7, 1),
            hasta=date(2026, 7, 3),
            filtros=[
                FiltroCampo("RESPUESTADEVALIDEZCPESUNAT", "ACEPTADO"),
                FiltroCampo("ELCOMPROBANTEQUEESTPRESENTANDO", "SI"),
            ],
        ),
    ),
    (
        "listar_por_valor_y_cabecera",
        detalle_repo,
        lambda: detalle_repo.listar_por_valor_y_cabecera(
            1092, USUARIO, "FECHADEVENCIMIENTO", None, valor_desde=date(2026, 10, 1), limite=5
        ),
    ),
    (
        "leer_pares_de_campos",
        detalle_repo,
        lambda: detalle_repo.leer_pares_de_campos(
            1092, USUARIO, "IMPORTE", "IMPORTENETO", correlativo="COM1000000011", limite=1
        ),
    ),
    (
        "agrupar_por_valor (sin filtros)",
        detalle_repo,
        lambda: detalle_repo.agrupar_por_valor(1092, USUARIO, "PROVEEDOR"),
    ),
    (
        "agrupar_por_valor (con filtros)",
        detalle_repo,
        lambda: detalle_repo.agrupar_por_valor(
            1092, USUARIO, "TIPODEMONEDA", filtros=[FiltroCampo("PROVEEDOR", "ACME SAC")]
        ),
    ),
    (
        "agrupar_por_valor_numerico",
        detalle_repo,
        lambda: detalle_repo.agrupar_por_valor_numerico(
            1092,
            USUARIO,
            "PROVEEDOR",
            "IMPORTE",
            operacion="SUM",
            filtros=[FiltroCampo("TIPODEMONEDA", "Soles (S/)")],
        ),
    ),
    (
        "extremo_numerico",
        detalle_repo,
        lambda: detalle_repo.extremo_numerico(1092, USUARIO, "IMPORTE", direccion="MAX", limite=1),
    ),
    (
        "contar_registros (sin filtros)",
        formitem_repo,
        lambda: formitem_repo.contar_registros(1092, USUARIO),
    ),
    (
        "contar_registros (con filtros de cabecera)",
        formitem_repo,
        lambda: formitem_repo.contar_registros(
            1092,
            USUARIO,
            FiltroRegistros(
                estado="RECHAZADO",
                anulado=False,
                finalizado=True,
                creador="alguien@dominio.pe",
                desde=date(2026, 7, 1),
                hasta=date(2026, 7, 3),
            ),
        ),
    ),
    (
        "obtener_registro",
        formitem_repo,
        lambda: formitem_repo.obtener_registro(1092, USUARIO, correlativo="COM1000000011"),
    ),
    (
        "listar_registros (por defecto)",
        formitem_repo,
        lambda: formitem_repo.listar_registros(1092, USUARIO),
    ),
    (
        "listar_registros (ascendente y con filtros)",
        formitem_repo,
        lambda: formitem_repo.listar_registros(
            1092,
            USUARIO,
            FiltroRegistros(estado="RECHAZADO", finalizado=False),
            limite=5,
            orden="fecha_asc",
        ),
    ),
]


@pytest.fixture(name="capturas")
def fixture_capturas(
    monkeypatch: pytest.MonkeyPatch,
) -> list[tuple[str, str, dict[str, Any]]]:
    """Deja `run_query` capturando (módulo, SQL, parámetros) en los módulos de `app.db`."""
    capturadas: list[tuple[str, str, dict[str, Any]]] = []

    for nombre in MODULOS:
        modulo = importlib.import_module(nombre)

        def doble(
            sql: str,
            parametros: dict[str, Any],
            engine: Any = None,
            *,
            _nombre: str = nombre,
        ) -> list[Any]:
            capturadas.append((_nombre, sql, parametros))
            return [FilaDeRespuesta()]

        monkeypatch.setattr(modulo, "run_query", doble)

    return capturadas


@pytest.mark.parametrize("nombre, _modulo, llamada", CASOS, ids=[caso[0] for caso in CASOS])
def test_la_consulta_y_sus_parametros_encajan(
    capturas: list[tuple[str, str, dict[str, Any]]],
    nombre: str,
    _modulo: Any,
    llamada: Callable[[], object],
) -> None:
    """Los marcadores del SQL y los parámetros enviados son **el mismo conjunto**."""
    llamada()

    assert capturas, f"{nombre}: no llegó a consultar la base de datos"
    for modulo, sql, parametros in capturas:
        marcadores = set(MARCADOR.findall(sql))
        faltan = marcadores - set(parametros)
        sobran = set(parametros) - marcadores
        assert not faltan, f"{modulo}: el SQL usa {sorted(faltan)} y no se envían"
        assert not sobran, f"{modulo}: se envían {sorted(sobran)} que el SQL no usa"


def test_ninguna_consulta_pone_parametros_en_un_comentario() -> None:
    """Un `:nombre` dentro de un comentario `--` revienta la consulta (D85).

    SQLAlchemy lo cuenta como marcador y el driver no, así que el número de parámetros no cuadra.
    """
    sospechosas: list[str] = []
    for nombre_modulo in MODULOS:
        modulo = importlib.import_module(nombre_modulo)
        for nombre, valor in vars(modulo).items():
            if not isinstance(valor, str) or ":" not in valor:
                continue
            for linea in valor.splitlines():
                if linea.strip().startswith("--") and MARCADOR.search(linea):
                    sospechosas.append(f"{nombre_modulo}.{nombre}: {linea.strip()}")

    assert not sospechosas, "hay parámetros dentro de comentarios SQL: " + "; ".join(sospechosas)


def _funciones_que_consultan(nombre_modulo: str) -> set[str]:
    """Funciones cuyo cuerpo contiene una llamada a `run_query`."""
    ruta = pathlib.Path(importlib.import_module(nombre_modulo).__file__ or "")
    arbol = ast.parse(ruta.read_text(encoding="utf-8"))
    nombres: set[str] = set()
    for nodo in ast.walk(arbol):
        if not isinstance(nodo, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for hijo in ast.walk(nodo):
            if (
                isinstance(hijo, ast.Call)
                and isinstance(hijo.func, ast.Name)
                and hijo.func.id == "run_query"
            ):
                nombres.add(nodo.name)
                break
    return nombres


def test_las_funciones_que_consultan_estan_auditadas() -> None:
    """Si aparece una función que consulta y no se audita, esta prueba falla.

    La lista de casos se mantiene a mano, pero olvidarse de uno nuevo tiene que doler: es la forma
    de que esta auditoría no se quede corta con el tiempo.
    """
    auditadas = {nombre.split(" ")[0] for nombre, _modulo, _llamada in CASOS}
    consultan: set[str] = set()
    for nombre_modulo in MODULOS:
        consultan |= _funciones_que_consultan(nombre_modulo)

    assert consultan <= auditadas, (
        f"funciones que consultan y no se auditan: {sorted(consultan - auditadas)}"
    )
    # Y que la prueba no pase «por vacío»: las que conocemos tienen que estar.
    assert {"contar_por_valor_y_cabecera", "extremo_numerico", "listar_registros"} <= auditadas
