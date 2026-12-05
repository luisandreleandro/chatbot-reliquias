"""Purga a mano los artefactos caducados (T8.6).

Existe para poder hacerlo **sin esperar** al mantenimiento automático: tras un cambio de retención,
antes de una copia de seguridad o para comprobar que la limpieza funciona. La lógica es la misma que
corre dentro del contenedor (`app.artifacts.maintenance`), no una copia.

Ojo con el directorio: `ARTIFACTS_DIR` es un **volumen del contenedor** (`/data/artifacts`), así que
ejecutado desde el repositorio borrará los archivos que vea *ese* proceso. Con el servicio en Docker
el mantenimiento automático (cada `MAINTENANCE_MINUTES`) ya hace el trabajo dentro; esto es para el
caso «quiero que pase ahora».

Uso:
    python -m poetry run python -m scripts.purgar_artefactos
    python -m poetry run python -m scripts.purgar_artefactos --json
"""

from __future__ import annotations

import argparse
import asyncio
import json
from collections.abc import Sequence

from app.artifacts.maintenance import purgar_caducados
from app.config import get_settings
from app.core.consola import preparar_consola
from app.db.pg import dispose_pg, pg_disponible, sesion_de_pg


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Argumentos de línea de comandos."""
    parser = argparse.ArgumentParser(description="Purga los artefactos caducados.")
    parser.add_argument("--json", action="store_true", help="Salida JSON en lugar de texto")
    return parser.parse_args(argv)


async def run(argv: Sequence[str] | None = None) -> int:
    """Ejecuta la purga y devuelve el código de salida."""
    args = parse_args(argv)
    preparar_consola()
    settings = get_settings()

    if not await pg_disponible(settings):
        print("[FALLO] PostgreSQL no responde: no se puede saber qué caducó.")
        return 1

    try:
        async with sesion_de_pg(settings) as sesion:
            resumen = await purgar_caducados(sesion, settings)
    except Exception as exc:  # un fallo aquí debe verse, no pasar en silencio
        print(f"[FALLO] {type(exc).__name__}: {exc}")
        return 1
    finally:
        await dispose_pg()

    if args.json:
        print(
            json.dumps(
                {"archivos_borrados": resumen.archivos, "pendientes": list(resumen.pendientes)}
            )
        )
        return 0

    print(f"Artefactos caducados: archivos borrados = {resumen.archivos}")
    if resumen.pendientes:
        print(f"No se pudieron borrar {len(resumen.pendientes)} (mirar a mano):")
        for nombre in resumen.pendientes:
            print(f"  - {nombre}")
    else:
        print("Nada pendiente.")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Punto de entrada."""
    return asyncio.run(run(argv))


if __name__ == "__main__":  # pragma: no cover - entrada de consola
    raise SystemExit(main())
