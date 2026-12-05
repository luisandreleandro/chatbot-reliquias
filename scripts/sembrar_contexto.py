"""Copia el contexto de negocio de un formulario a otro (T10.7, RF-25/D83).

**Para qué.** Desde T10.7 el vocabulario que usa `buscar_campo` («monto» → *Importe*, «concepto» →
*Descripción*) vive en la tabla `contexto_formulario`; el mapa que había en código
(`app/catalog/sinonimos.py`) se retiró. La consecuencia buena es que el negocio ajusta el
vocabulario sin desplegar y cada formulario tiene el suyo; la consecuencia que hay que atender es
que un formulario **nace sin vocabulario**: en él, «monto» no encuentra nada. Este script copia el
contexto de un formulario que ya lo tiene (la *plantilla*) al formulario nuevo, y de ahí en
adelante el negocio lo ajusta desde la pantalla de administración.

**Qué no copia.** Por defecto solo el **vocabulario de búsqueda** (`sinonimo`, `termino`). Las
`regla` y `asuncion` son texto normativo de *ese* formulario —hablan de sus campos y de sus
validaciones—, así que copiarlas sin revisarlas sería peor que no tenerlas; se piden en `--tipos`.

Uso:
    python -m poetry run python -m scripts.sembrar_contexto --listar
    python -m poetry run python -m scripts.sembrar_contexto --desde 1092 --hasta 1234
    python -m poetry run python -m scripts.sembrar_contexto --desde 1092 --hasta 1234 --sobrescribir
    python -m poetry run python -m scripts.sembrar_contexto --desde 1092 --hasta 1234 --tipos regla

Cada fila pasa por `contexto_repo.crear`, que valida y deja constancia en el historial (RF-26),
igual que si se hubiera cargado desde la pantalla de administración.
"""

from __future__ import annotations

import argparse
import asyncio
import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.catalog.contexto import ContextoInvalido
from app.config import get_settings
from app.db import contexto_repo
from app.db.pg import sesion_de_pg

#: Quién firma la copia en el historial: es una carga inicial, no una persona concreta.
AUTOR_POR_DEFECTO = "carga-inicial"

#: Lo que se copia por defecto: **vocabulario de búsqueda** (ver el docstring del módulo).
TIPOS_POR_DEFECTO = ("sinonimo", "termino")


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Argumentos de línea de comandos."""
    parser = argparse.ArgumentParser(
        description="Copia el contexto de negocio de un formulario a otro."
    )
    parser.add_argument(
        "--listar", action="store_true", help="Muestra qué formularios tienen contexto cargado"
    )
    parser.add_argument("--desde", type=int, help="Formulario del que se copia (plantilla)")
    parser.add_argument("--hasta", type=int, help="Formulario al que se copia (el nuevo)")
    parser.add_argument(
        "--tipos",
        default=",".join(TIPOS_POR_DEFECTO),
        help=f"Tipos a copiar, separados por comas (por defecto: {','.join(TIPOS_POR_DEFECTO)})",
    )
    parser.add_argument(
        "--sobrescribir",
        action="store_true",
        help="Actualiza las entradas que ya existan en el destino (por defecto se omiten)",
    )
    parser.add_argument(
        "--username",
        default=AUTOR_POR_DEFECTO,
        help=f"Quién firma la copia en el historial (por defecto: {AUTOR_POR_DEFECTO})",
    )
    return parser.parse_args(argv)


async def listar(sesion: AsyncSession) -> int:
    """Muestra el contexto cargado por formulario (y avisa si no hay ninguno)."""
    resumen = await contexto_repo.resumen_por_formulario(sesion)
    if not resumen:
        print("No hay ningún formulario con contexto cargado.")
        return 1

    por_formulario: dict[int, list[str]] = {}
    for fila in resumen:
        por_formulario.setdefault(fila["cod_form"], []).append(f"{fila['tipo']}={fila['total']}")
    for cod_form, partes in sorted(por_formulario.items()):
        print(f"{cod_form}: {', '.join(partes)}")
    print(
        "\nUn formulario que no aparezca aquí **no tiene** vocabulario: usa --desde <plantilla> "
        "--hasta <nuevo> para copiárselo."
    )
    return 0


async def copiar(sesion: AsyncSession, args: argparse.Namespace) -> int:
    """Copia las entradas de la plantilla al formulario nuevo, sin duplicar las que ya existan."""
    tipos = {tipo.strip() for tipo in args.tipos.split(",") if tipo.strip()}
    if not tipos:
        print("ERROR: --tipos no puede quedar vacío")
        return 2
    if args.desde == args.hasta:
        print("ERROR: --desde y --hasta no pueden ser el mismo formulario")
        return 2

    origen = [
        fila for fila in await contexto_repo.listar(sesion, args.desde) if fila["tipo"] in tipos
    ]
    if not origen:
        print(
            f"No hay nada que copiar: el formulario {args.desde} no tiene entradas "
            f"de {', '.join(sorted(tipos))}."
        )
        return 1

    # El destino se mira **con inactivos**: una entrada dada de baja sigue ocupando la clave única
    # `(cod_form, tipo, clave)`, así que hay que verla para actualizarla en vez de chocar con ella.
    existentes: dict[tuple[str, str], dict[str, Any]] = {
        (fila["tipo"], fila["clave"]): fila
        for fila in await contexto_repo.listar(sesion, args.hasta, incluir_inactivos=True)
    }

    creadas = actualizadas = omitidas = 0
    try:
        for fila in origen:
            actual = existentes.get((fila["tipo"], fila["clave"]))
            if actual is None:
                await contexto_repo.crear(
                    sesion,
                    cod_form=args.hasta,
                    tipo=fila["tipo"],
                    clave=fila["clave"],
                    valor=fila["valor"],
                    campo=fila["campo"],
                    prioridad=int(fila["prioridad"]),
                    username=args.username,
                )
                creadas += 1
            elif args.sobrescribir:
                await contexto_repo.actualizar(
                    sesion,
                    uuid.UUID(actual["id"]),
                    username=args.username,
                    valor=fila["valor"],
                    campo=fila["campo"],
                    prioridad=int(fila["prioridad"]),
                    activo=True,
                )
                actualizadas += 1
            else:
                omitidas += 1
    except ContextoInvalido as exc:
        print(f"ERROR: {exc}")
        return 1

    # Sin `commit` aquí: la transacción la cierra quien abrió la sesión (`sesion_de_pg` confirma al
    # salir). Así el script y las pruebas comparten el mismo camino y una prueba puede deshacerlo.
    await sesion.flush()
    print(
        f"{args.desde} → {args.hasta}: {creadas} creadas, {actualizadas} actualizadas, "
        f"{omitidas} omitidas (tipos: {', '.join(sorted(tipos))}; firma: {args.username})."
    )
    activas = await contexto_repo.contar_activos(sesion, args.hasta)
    print(f"El formulario {args.hasta} queda con {activas} entradas activas.")
    if omitidas and not args.sobrescribir:
        print("Las omitidas ya existían en el destino: repite con --sobrescribir para igualarlas.")
    return 0


async def main(argv: Sequence[str] | None = None) -> int:
    """Punto de entrada del script."""
    args = parse_args(argv)
    if not args.listar and (args.desde is None or args.hasta is None):
        print("ERROR: indica --listar, o bien --desde <plantilla> con --hasta <nuevo>")
        return 2

    settings = get_settings()
    async with sesion_de_pg(settings) as sesion:
        if args.listar:
            return await listar(sesion)
        return await copiar(sesion, args)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
