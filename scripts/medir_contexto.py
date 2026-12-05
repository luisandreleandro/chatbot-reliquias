"""Coste real del contexto por formulario en el prompt (uso manual, no forma parte de la suite).

El bloque `CONTEXTO` viaja en el prompt del sistema de **cada** llamada al modelo, así que su
tamaño es dinero (Fase 10, `docs/10_RENDIMIENTO.md §5`). Lo que hay en la tabla, sin embargo, no es
todo lo que se paga: los **términos** (vocabulario y sinónimos) alimentan la búsqueda de campos y
**no** se renderizan en el prompt; solo las **reglas y asunciones** lo hacen.

Este script mide, contra la base real, cuánto ocupa ese bloque hoy en cada formulario y cuánto
crecería el prompt si el negocio lo llenara hasta el presupuesto.

Uso:  python -m poetry run python -m scripts.medir_contexto [--formulario 1092] [--bloque]
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Sequence

from app.agent.prompts import CONTEXTO, formatear_contexto
from app.config import Settings, get_settings
from app.db import contexto_repo
from app.db.pg import sesion_de_pg

#: Formularios que se miden cuando no se pasa `--formulario`.
FORMULARIOS = (1092, 1116, 1121, 1127)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Argumentos de línea de comandos."""
    parser = argparse.ArgumentParser(description="Mide el coste del contexto por formulario.")
    parser.add_argument(
        "--formulario",
        type=int,
        action="append",
        dest="formularios",
        help="Código de formulario a medir (repetible; por defecto, los cuatro del piloto)",
    )
    parser.add_argument("--bloque", action="store_true", help="Imprime el bloque renderizado")
    return parser.parse_args(argv)


async def medir(settings: Settings, codigos: Sequence[int], mostrar_bloque: bool) -> int:
    """Imprime las cifras de cada formulario y devuelve el código de salida."""
    presupuesto = settings.contexto_max_caracteres
    print(f"presupuesto (CONTEXTO_MAX_CARACTERES): {presupuesto} caracteres")
    print(
        f"{'form':<6} {'entra':>6} {'term':>5} {'reglas':>7} {'bloque':>7} "
        f"{'prompt+':>8} {'tokens~':>8}"
    )
    con_bloque = 0
    async with sesion_de_pg(settings) as sesion:
        for cod_form in codigos:
            await contexto_repo.refrescar(sesion, cod_form=cod_form)
            entradas = contexto_repo.entradas(cod_form)
            terminos = contexto_repo.terminos(cod_form)
            reglas = contexto_repo.reglas(cod_form)
            bloque = formatear_contexto(reglas, max_caracteres=presupuesto)
            tamano = len(bloque or "")
            # Lo que crece el prompt: el bloque más la plantilla `CONTEXTO` que lo envuelve
            # (los términos no se renderizan: son vocabulario de búsqueda, no texto del prompt).
            anadido = len(CONTEXTO.format(contexto=bloque)) + 2 if bloque else 0
            con_bloque += 1 if tamano else 0
            print(
                f"{cod_form:<6} {len(entradas):>6} {len(terminos):>5} {len(reglas):>7} "
                f"{tamano:>7} {anadido:>8} {anadido / 4:>8.0f}"
            )
            if mostrar_bloque:
                print(bloque or "       (sin reglas ni asunciones: el bloque no se añade)")
    print(
        f"formularios con bloque en el prompt: {con_bloque} de {len(codigos)} "
        "(los términos de los demás solo alimentan `buscar_campo`)"
    )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Punto de entrada del comando (`python -m scripts.medir_contexto`)."""
    args = parse_args(argv)
    settings = get_settings()
    codigos = list(args.formularios or FORMULARIOS)
    return asyncio.run(medir(settings, codigos, args.bloque))


if __name__ == "__main__":  # pragma: no cover - script manual
    raise SystemExit(main())
