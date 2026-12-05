"""Utilidades de consola para los scripts de línea de comandos.

Vive en `app/` (y no en cada script) para que los scripts puedan compartirla sin depender unos de
otros: un script que importa de otro `script` obliga al verificador de tipos a analizar el mismo
archivo con dos nombres de módulo distintos.
"""

from __future__ import annotations

import sys


def preparar_consola() -> None:
    """Fuerza UTF-8 en la salida estándar.

    La consola de Windows usa cp1252 por defecto, así que imprimir una tilde (o una flecha, como
    hace la salida de un diagnóstico) falla con `UnicodeEncodeError`. Es preferible arreglar la
    salida aquí que escribir sin tildes en todas partes.
    """
    for flujo in (sys.stdout, sys.stderr):
        configurar = getattr(flujo, "reconfigure", None)
        if configurar is not None:
            configurar(encoding="utf-8", errors="replace")
