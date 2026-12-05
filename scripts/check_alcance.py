"""Mide el alcance real de cada usuario del bot (T2.6 ampliada).

Con las funciones de producción nuevas (`docs/UFN_FORMITEM.sql`), **la cantidad de registros que
ve un usuario depende de su tipo, su área y su participación en el workflow**:

- Tipos «amplios» (`T`, `Q`, `CON`, `TIC`, `SUP`, y administradores del formulario) ven **todos**
  los registros del formulario.
- Tipos restringidos (`C`, `A`, `Q`, `CON`, `COM`, `ADM`) ven solo los registros **de su área**
  (salvo que sean administradores) creados **por ellos mismos**, **más** aquellos en los que
  participan en el workflow (`WFLUSUARIO`).

Este script imprime, por usuario y formulario habilitado, cuántos registros ve y cómo se
desglosan por estado. Sirve para (a) fijar expectativas de pruebas y (b) detectar de un vistazo
si un cambio en las funciones altera el alcance.

Uso:
    poetry run python -m scripts.check_alcance
    poetry run python -m scripts.check_alcance --username RUBEN.ROJO@MACONED.COM
    poetry run python -m scripts.check_alcance --formato json
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from typing import Any

from app.catalog.service import formularios_habilitados
from app.db.formitem_repo import contar_registros, listar_registros
from app.db.mssql import dispose_engine, run_query

# Usuarios con `cUsaChatbot='1'`, con el tipo y el área que deciden su alcance.
USUARIOS_DEL_BOT = """
SELECT U.cUsername AS username, U.cCodTipo AS tipo, U.eCodEmpresa AS empresa,
       U.eCodArea AS area, U.cActivo AS activo
FROM dbo.USUARIO U
WHERE EXISTS (
    SELECT 1 FROM dbo.USUARIOFORMULARIO UF
    WHERE UF.cUsername = U.cUsername AND UF.cUsaChatbot = '1'
)
ORDER BY U.cCodTipo, U.cUsername
"""


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Argumentos de línea de comandos."""
    parser = argparse.ArgumentParser(description="Mide el alcance de los usuarios del bot.")
    parser.add_argument("--username", default=None, help="Solo este usuario")
    parser.add_argument("--limite", type=int, default=3, help="Correlativos de muestra")
    parser.add_argument("--formato", choices=["texto", "json"], default="texto")
    return parser.parse_args(argv)


def _usuarios(username: str | None) -> list[dict[str, Any]]:
    filas = run_query(USUARIOS_DEL_BOT, {})
    if username:
        filas = [f for f in filas if f["username"] == username]
    return filas


def _alcance(username: str, limite: int) -> list[dict[str, Any]]:
    """Conteo y muestra de correlativos por cada formulario habilitado del usuario."""
    resultado: list[dict[str, Any]] = []
    for formulario in formularios_habilitados(username):
        resumen = contar_registros(formulario.cod_form, username)
        muestra = listar_registros(formulario.cod_form, username, limite=limite)
        resultado.append(
            {
                "cod_form": formulario.cod_form,
                "nombre": formulario.nombre,
                "prefijo": formulario.prefijo,
                "total": resumen.total,
                "anulados": resumen.anulados,
                "finalizados": resumen.finalizados,
                "primeros": [r.correlativo for r in muestra],
            }
        )
    return resultado


def _texto(fila: dict[str, Any], alcance: list[dict[str, Any]]) -> None:
    cabecera = (
        f"{fila['username']}  tipo={fila['tipo']}  empresa={fila['empresa']}  "
        f"area={fila['area']}  activo={fila['activo']}"
    )
    print(cabecera)
    if not alcance:
        print("    (sin formularios habilitados)")
    for datos in alcance:
        print(
            f"    {datos['cod_form']} {datos['prefijo']:<5} {datos['nombre'][:32]:<32}"
            f" total={datos['total']:<5} anulados={datos['anulados']:<4}"
            f" finalizados={datos['finalizados']:<5} primeros={datos['primeros']}"
        )
    print()


def main(argv: Sequence[str] | None = None) -> int:
    """Punto de entrada."""
    args = parse_args(argv)
    try:
        usuarios = _usuarios(args.username)
        if not usuarios:
            print("[FALLO] No hay usuarios con cUsaChatbot='1' que coincidan.")
            return 1

        informe = [
            {**fila, "formularios": _alcance(str(fila["username"]), args.limite)}
            for fila in usuarios
        ]
    except Exception as exc:
        print(f"[FALLO] {type(exc).__name__}: {str(exc)[:400]}")
        return 1
    finally:
        dispose_engine()

    if args.formato == "json":
        print(json.dumps(informe, indent=2, ensure_ascii=False, default=str))
    else:
        for fila, datos in zip(informe, informe, strict=True):
            _texto(fila, datos["formularios"])

    return 0


if __name__ == "__main__":
    sys.exit(main())
