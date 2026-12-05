"""Descubre con datos reales los tipos, formatos y catálogos de valores (T1.4).

Sirve para completar `docs/09_DICCIONARIO_DATOS.md §3.1/§6` y `app/catalog/datatypes.py`:
qué `TipoDato` existen, con qué formato viene `Valor` (números, fechas, `SI/NO`) y qué
valores toma `Estado`.

Uso:
    poetry run python -m scripts.discover_catalog
    poetry run python -m scripts.discover_catalog --all
    poetry run python -m scripts.discover_catalog --cod-form 1092 --limite 15

No lee tablas base de registros: solo `UFN_FORMITEM` / `UFN_FORMITEM_DETALLE` y metadatos
de formularios habilitados (`03_DATOS_SQL.md §4`).
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from typing import Any

from app.config import get_settings
from app.db.mssql import dispose_engine, run_query

FORMULARIO_DESTACADO = 1092
FORMS_POR_DEFECTO = (1092, 1121)

FORMULARIOS_HABILITADOS = """
SELECT UF.eCodForm AS cod_form, F.cNombre AS nombre, F.cPrefijo AS prefijo
FROM dbo.USUARIOFORMULARIO UF
JOIN dbo.USUARIO U ON U.cUsername = UF.cUsername AND U.cActivo = '1'
JOIN dbo.FORMULARIO F ON F.eCodForm = UF.eCodForm
WHERE UF.cUsername = :username AND UF.cUsaChatbot = '1'
ORDER BY F.cNombre
"""

ESTADOS_USUARIOS_BOT = """
SELECT U.cUsername AS username, U.cActivo AS activo, U.cCodTipo AS tipo,
       U.eCodEmpresa AS empresa, U.eCodArea AS area,
       COUNT(UF.eCodForm) AS formularios_bot
FROM dbo.USUARIO U
LEFT JOIN dbo.USUARIOFORMULARIO UF
       ON UF.cUsername = U.cUsername AND UF.cUsaChatbot = '1'
GROUP BY U.cUsername, U.cActivo, U.cCodTipo, U.eCodEmpresa, U.eCodArea
HAVING COUNT(UF.eCodForm) > 0
ORDER BY formularios_bot DESC, U.cUsername
"""

USUARIOS_SIN_BOT = """
SELECT TOP (:limite) U.cUsername AS username, U.cActivo AS activo, U.cCodTipo AS tipo,
       U.eCodEmpresa AS empresa, U.eCodArea AS area
FROM dbo.USUARIO U
WHERE NOT EXISTS (
    SELECT 1 FROM dbo.USUARIOFORMULARIO UF
    WHERE UF.cUsername = U.cUsername AND UF.cUsaChatbot = '1'
)
ORDER BY U.cUsername
"""

TIPOS_POR_FORMULARIO = """
SELECT TipoDato, COUNT(*) AS filas, COUNT(DISTINCT NombreCampo) AS campos
FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
GROUP BY TipoDato
ORDER BY filas DESC
"""

VALORES_FRECUENTES = """
SELECT TOP (:limite) Valor, COUNT(*) AS n
FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
WHERE TipoDato = :tipo
GROUP BY Valor
ORDER BY n DESC, Valor
"""

CAMPOS_POR_POSICION = """
SELECT Posicion, COUNT(DISTINCT NombreCampo) AS campos, COUNT(*) AS filas
FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
GROUP BY Posicion
ORDER BY filas DESC
"""

ESTADOS = """
SELECT Estado, COUNT(*) AS n,
       SUM(CASE WHEN Anulado = 'SI' THEN 1 ELSE 0 END)    AS anulados,
       SUM(CASE WHEN Finalizado = 'SI' THEN 1 ELSE 0 END) AS finalizados
FROM dbo.UFN_FORMITEM(:cod_form, :username)
GROUP BY Estado
ORDER BY n DESC
"""

CALIDAD_CABECERA = """
SELECT COUNT(*) AS total,
       SUM(CASE WHEN Anulado IS NULL OR Anulado = '' THEN 1 ELSE 0 END) AS anulado_vacio,
       SUM(CASE WHEN Finalizado IS NULL OR Finalizado = '' THEN 1 ELSE 0 END) AS finalizado_vacio,
       SUM(CASE WHEN Comentarios IS NULL OR LTRIM(RTRIM(Comentarios)) = ''
                THEN 1 ELSE 0 END) AS sin_comentario
FROM dbo.UFN_FORMITEM(:cod_form, :username)
"""

CAMPOS_CON_LISTA = """
SELECT NombreCampo, EtiquetaCampo, TipoDato, COUNT(*) AS filas,
       COUNT(DISTINCT Valor) AS codigos, COUNT(DISTINCT ValorListaSeleccion) AS mostrados
FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
WHERE TieneListaSeleccion = 'SI'
GROUP BY NombreCampo, EtiquetaCampo, TipoDato
ORDER BY filas DESC
"""

PARES_DE_LISTA = """
SELECT TOP (:limite) Valor AS codigo, ValorListaSeleccion AS mostrado, COUNT(*) AS n
FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
WHERE NombreCampo = :campo
GROUP BY Valor, ValorListaSeleccion
ORDER BY n DESC, Valor
"""

DUPLICADOS = """
SELECT COUNT(*) AS filas,
       COUNT(DISTINCT CONCAT(CodCampo, '|', CAST(CodItem AS VARCHAR(20)))) AS campos_distintos
FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
WHERE Correlativo = :correlativo
"""

CAMPOS_DEL_REGISTRO = """
SELECT NombreCampo, EtiquetaCampo, TipoDato, Posicion, TieneListaSeleccion,
       Valor, ValorListaSeleccion, Grupo
FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
WHERE Correlativo = :correlativo
ORDER BY Posicion, OrdenGrupo, OrdenItem
"""


def _cabecera(titulo: str) -> None:
    print(f"\n=== {titulo} ===")


def _tabla(filas: list[dict[str, Any]], columnas: Sequence[str]) -> None:
    for fila in filas:
        valores = "  ".join(f"{col}={fila.get(col)!r}" for col in columnas)
        print(f"  {valores}")


def formularios_habilitados(username: str) -> list[dict[str, Any]]:
    """Formularios con `cUsaChatbot='1'` para el usuario."""
    return run_query(FORMULARIOS_HABILITADOS, {"username": username})


def analizar_formulario(cod_form: int, username: str, limite: int) -> None:
    """Muestra tipos, formatos de valor, posiciones y estados de un formulario."""
    _cabecera(f"Formulario {cod_form} – tipos de dato")
    tipos = run_query(TIPOS_POR_FORMULARIO, {"cod_form": cod_form, "username": username})
    if not tipos:
        print("  (sin filas: el usuario no tiene cUsaChatbot en este formulario o no hay datos)")
        return
    _tabla(tipos, ("TipoDato", "filas", "campos"))

    for fila in tipos:
        tipo = str(fila["TipoDato"])
        valores = run_query(
            VALORES_FRECUENTES,
            {"cod_form": cod_form, "username": username, "tipo": tipo, "limite": limite},
        )
        resumen = ", ".join(f"{valor['Valor']!r}({valor['n']})" for valor in valores)
        print(f"  · {tipo}: {resumen}")

    _cabecera(f"Formulario {cod_form} – posiciones")
    _tabla(
        run_query(CAMPOS_POR_POSICION, {"cod_form": cod_form, "username": username}),
        ("Posicion", "campos", "filas"),
    )

    _cabecera(f"Formulario {cod_form} – estados (cabecera)")
    _tabla(
        run_query(ESTADOS, {"cod_form": cod_form, "username": username}),
        ("Estado", "n", "anulados", "finalizados"),
    )
    _tabla(
        run_query(CALIDAD_CABECERA, {"cod_form": cod_form, "username": username}),
        ("total", "anulado_vacio", "finalizado_vacio", "sin_comentario"),
    )

    _cabecera(f"Formulario {cod_form} – campos con lista de selección")
    con_lista = run_query(CAMPOS_CON_LISTA, {"cod_form": cod_form, "username": username})
    if not con_lista:
        print("  (ninguno)")
    for fila in con_lista:
        print(
            f"  · {fila['NombreCampo']} ({fila['TipoDato']}) filas={fila['filas']} "
            f"codigos={fila['codigos']} mostrados={fila['mostrados']}"
        )
        print(f"    etiqueta: {fila['EtiquetaCampo']!r}")
        pares = run_query(
            PARES_DE_LISTA,
            {
                "cod_form": cod_form,
                "username": username,
                "campo": fila["NombreCampo"],
                "limite": limite,
            },
        )
        for par in pares:
            print(f"    codigo={par['codigo']!r} -> mostrado={par['mostrado']!r} (n={par['n']})")


def analizar_registro(cod_form: int, username: str, correlativo: str) -> None:
    """Vuelca los campos de un registro e informa de posibles filas duplicadas."""
    _cabecera(f"Registro {correlativo} (formulario {cod_form})")
    conteo = run_query(
        DUPLICADOS,
        {"cod_form": cod_form, "username": username, "correlativo": correlativo},
    )
    if conteo:
        filas = int(conteo[0]["filas"] or 0)
        distintos = int(conteo[0]["campos_distintos"] or 0)
        aviso = "  AVISO: HAY DUPLICADOS" if filas != distintos else ""
        print(f"  filas={filas}  campos_distintos={distintos}{aviso}")

    for fila in run_query(
        CAMPOS_DEL_REGISTRO,
        {"cod_form": cod_form, "username": username, "correlativo": correlativo},
    ):
        es_lista = fila["TieneListaSeleccion"] == "SI"
        lista = f" lista={fila['ValorListaSeleccion']!r}" if es_lista else ""
        print(
            f"  [{fila['Posicion']}] {fila['NombreCampo']} ({fila['TipoDato']}) "
            f"valor={fila['Valor']!r}{lista}"
        )
        print(f"      etiqueta: {fila['EtiquetaCampo']!r}  grupo={fila['Grupo']!r}")


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Argumentos de línea de comandos."""
    parser = argparse.ArgumentParser(description="Descubre tipos y catálogos reales.")
    parser.add_argument("--cod-form", type=int, action="append", dest="cod_forms")
    parser.add_argument("--all", action="store_true", help="Analiza todos los habilitados")
    parser.add_argument("--limite", type=int, default=8, help="Valores de muestra por tipo")
    parser.add_argument("--registro", default=None, help="Vuelca los campos de este correlativo")
    parser.add_argument("--usuarios", action="store_true", help="Lista usuarios de prueba")
    parser.add_argument("--username", default=None)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Punto de entrada."""
    args = parse_args(argv)
    settings = get_settings()
    username = args.username or settings.dev_username

    try:
        if args.cod_forms:
            cod_forms = list(dict.fromkeys(args.cod_forms))
        elif args.all:
            cod_forms = [int(f["cod_form"]) for f in formularios_habilitados(username)]
        else:
            cod_forms = list(FORMS_POR_DEFECTO)

        print(f"Usuario: {username}")
        habilitados = formularios_habilitados(username)
        print(f"Formularios con cUsaChatbot='1': {len(habilitados)}")
        _tabla(habilitados, ("cod_form", "nombre", "prefijo"))

        for cod_form in cod_forms:
            analizar_formulario(cod_form, username, args.limite)

        if args.registro:
            cod_form_registro = cod_forms[0] if cod_forms else FORMULARIO_DESTACADO
            analizar_registro(cod_form_registro, username, args.registro)

        if args.usuarios:
            _cabecera("Usuarios con acceso al bot (cUsaChatbot='1')")
            _tabla(
                run_query(ESTADOS_USUARIOS_BOT, {}),
                ("username", "activo", "tipo", "empresa", "area", "formularios_bot"),
            )
            _cabecera("Usuarios SIN acceso al bot (para probar el 403)")
            _tabla(
                run_query(USUARIOS_SIN_BOT, {"limite": args.limite}),
                ("username", "activo", "tipo", "empresa", "area"),
            )
    except Exception as exc:
        print(f"[FALLO] {type(exc).__name__}: {str(exc)[:400]}")
        return 1
    finally:
        dispose_engine()

    return 0


if __name__ == "__main__":
    sys.exit(main())
