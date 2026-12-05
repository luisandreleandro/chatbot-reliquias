"""Limpieza de los artefactos caducados (T8.6).

Que un artefacto caducado **no se sirva** (`ARTIFACT_TTL_HOURS`) no basta: si nadie lo borra, el PNG
y sus cifras se quedan en el disco para siempre. Un gráfico no lleva datos personales, sí
**etiquetas y cifras de negocio** (el desglose de un checklist, el ranking de proveedores), así que
la retención declarada tiene que cumplirse de verdad.

Vive en `app/` —y no solo en un script— porque lo que borra tiene que correr **dentro del
contenedor**, que es donde está montado el volumen de los artefactos; los scripts de operación no
van en la imagen (`13_RUNBOOK §11`). Lo llama el mantenimiento periódico del `lifespan`, y el script
`scripts/purgar_artefactos.py` lo reutiliza para hacerlo a mano.

**Orden de borrado, decidido a propósito:** primero los **archivos** y después las **filas**. Al
revés, un archivo que no se pudiera borrar (permisos) quedaría **huérfano para siempre**, sin nada
que lo apunte; en este orden lo peor es una fila sin archivo, que la descarga ya trata como «no
existe» y que el log delata (`artefacto_sin_archivo`). Lo que no se puede resolver o borrar se
devuelve para poder mirarlo a mano.
"""

from __future__ import annotations

from dataclasses import dataclass

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.artifacts import store
from app.artifacts.store import ruta_de
from app.config import Settings

_registro = structlog.get_logger("app.artifacts.maintenance")


@dataclass(frozen=True, slots=True)
class ResumenDePurga:
    """Qué se borró y qué hubo que dejar."""

    archivos: int = 0
    pendientes: tuple[str, ...] = ()


async def purgar_caducados(sesion: AsyncSession, settings: Settings) -> ResumenDePurga:
    """Borra los artefactos caducados: primero los archivos, después las filas."""
    caducados = await store.expirados(sesion)

    borrados = 0
    pendientes: list[str] = []
    for ruta in caducados:
        destino = ruta_de(settings, ruta.name)
        if destino is None:
            pendientes.append(ruta.name)
            continue
        try:
            destino.unlink(missing_ok=True)
            borrados += 1
        except OSError:
            pendientes.append(ruta.name)

    if borrados or pendientes:
        _registro.info("artefactos_purgados", archivos=borrados, pendientes=len(pendientes))
        if pendientes:
            _registro.warning("artefactos_sin_borrar", rutas=pendientes)
    return ResumenDePurga(archivos=borrados, pendientes=tuple(pendientes))
