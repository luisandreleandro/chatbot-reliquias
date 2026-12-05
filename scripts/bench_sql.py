"""Mide la latencia de las funciones de datos y del catálogo (T1.6).

Sirve para decidir si hace falta caché adicional o pedir al equipo de BD una versión *inline*.
Las funciones son *multi-statement TVF*: materializan todo el formulario aunque se filtre por
un correlativo (`docs/03_DATOS_SQL.md §3`).

Uso:
    poetry run python -m scripts.bench_sql
    poetry run python -m scripts.bench_sql --iteraciones 20 --forms 1092 1121

No imprime credenciales.
"""

from __future__ import annotations

import argparse
import statistics
import sys
import time
from collections.abc import Callable, Sequence
from functools import partial

from app.catalog import service
from app.config import get_settings
from app.db.mssql import dispose_engine, run_query

CABECERA = "SELECT COUNT(*) AS n FROM dbo.UFN_FORMITEM(:cod_form, :username)"
DETALLE = "SELECT COUNT(*) AS n FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)"
DETALLE_UN_REGISTRO = """
SELECT COUNT(*) AS n
FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
WHERE Correlativo = :correlativo
"""


def percentil(muestras: Sequence[float], fraccion: float) -> float:
    """Percentil por interpolación lineal (sin dependencias externas)."""
    if not muestras:
        return 0.0
    ordenadas = sorted(muestras)
    if len(ordenadas) == 1:
        return ordenadas[0]
    posicion = fraccion * (len(ordenadas) - 1)
    inferior = int(posicion)
    superior = min(inferior + 1, len(ordenadas) - 1)
    peso = posicion - inferior
    return ordenadas[inferior] * (1 - peso) + ordenadas[superior] * peso


def medir(etiqueta: str, operacion: Callable[[], object], iteraciones: int) -> dict[str, float]:
    """Ejecuta `operacion` varias veces y devuelve sus tiempos en milisegundos."""
    primera = time.perf_counter()
    operacion()
    arranque = (time.perf_counter() - primera) * 1000

    muestras: list[float] = []
    for _ in range(iteraciones):
        inicio = time.perf_counter()
        operacion()
        muestras.append((time.perf_counter() - inicio) * 1000)

    resultado = {
        "primera": arranque,
        "min": min(muestras),
        "p50": percentil(muestras, 0.50),
        "p95": percentil(muestras, 0.95),
        "max": max(muestras),
        "media": statistics.fmean(muestras),
    }
    print(
        f"  {etiqueta:<42} primera={arranque:8.1f}  p50={resultado['p50']:7.1f}  "
        f"p95={resultado['p95']:7.1f}  max={resultado['max']:7.1f} ms"
    )
    return resultado


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Argumentos de línea de comandos."""
    parser = argparse.ArgumentParser(description="Mide la latencia de SQL Server.")
    parser.add_argument("--iteraciones", type=int, default=10)
    parser.add_argument("--forms", type=int, nargs="+", default=[1092, 1121])
    parser.add_argument("--correlativo", default="CHV0000000001")
    parser.add_argument("--username", default=None)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Punto de entrada."""
    args = parse_args(argv)
    settings = get_settings()
    username = args.username or settings.dev_username

    print(f"Usuario: {username} · iteraciones: {args.iteraciones}")
    print(f"Timeout de consulta configurado: {settings.sql_timeout_seconds} s")

    try:
        print("\n0) Referencia (coste fijo sin usar las funciones):")
        medir(
            "SELECT 1 (ida y vuelta)",
            partial(run_query, "SELECT 1 AS uno", {}),
            args.iteraciones,
        )
        medir(
            "tabla base FORMCAMPO (sin TVF)",
            partial(run_query, "SELECT COUNT(*) AS n FROM dbo.FORMCAMPO", {}),
            args.iteraciones,
        )

        print("\n1) Funciones de datos (sin caché):")
        for cod_form in args.forms:
            contexto: dict[str, object] = {"cod_form": cod_form, "username": username}
            medir(
                f"UFN_FORMITEM (cabecera {cod_form})",
                partial(run_query, CABECERA, contexto),
                args.iteraciones,
            )
            medir(
                f"UFN_FORMITEM_DETALLE (detalle {cod_form})",
                partial(run_query, DETALLE, contexto),
                args.iteraciones,
            )
        medir(
            f"detalle filtrado por {args.correlativo}",
            partial(
                run_query,
                DETALLE_UN_REGISTRO,
                {
                    "cod_form": args.forms[-1],
                    "username": username,
                    "correlativo": args.correlativo,
                },
            ),
            args.iteraciones,
        )

        print("\n2) Catálogo (caché TTL en memoria):")
        service.limpiar_cache()
        medir(
            "formularios habilitados (frío)",
            partial(service.formularios_habilitados, username),
            1,
        )
        medir(
            "formularios habilitados (cacheado)",
            partial(service.formularios_habilitados_cache, username),
            args.iteraciones,
        )
        service.limpiar_cache()
        medir(
            "campos del formulario (frío, 1 consulta)",
            partial(service.campos_de_formulario, args.forms[0], username),
            1,
        )
        medir(
            "campos del formulario (cacheado)",
            partial(service.campos_de_formulario, args.forms[0], username),
            args.iteraciones,
        )
        service.limpiar_cache()
        consulta_dificil = partial(
            service.buscar_campo,
            username,
            "los comprobantes que están afectos a detracción",
            cod_form=args.forms[0],
        )
        medir("buscar_campo difuso (frío)", consulta_dificil, 1)
        medir("buscar_campo difuso (cacheado)", consulta_dificil, args.iteraciones)
    except Exception as exc:
        print(f"[FALLO] {type(exc).__name__}: {str(exc)[:400]}")
        return 1
    finally:
        dispose_engine()

    return 0


if __name__ == "__main__":
    sys.exit(main())
