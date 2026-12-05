"""Herramientas de memoria de largo plazo: `recordar` y `olvidar` (T4.2c).

Igual que `app.tools.data`, importar este paquete **registra** las tools en `REGISTRO_POR_DEFECTO`
(lo hace el decorador `@herramienta`), que es lo que consume `construir_registro()`. Pertenecen a
la capacidad `memory`: si `TOOLS_ENABLED` no la incluye, no se ofrecen al modelo ni se pueden
ejecutar.
"""

from __future__ import annotations

from app.tools.memory.olvidar import OlvidarTool
from app.tools.memory.recordar import RecordarTool

#: Las tools de memoria (Fase 4, `docs/02_DISENO.md §4`).
TOOLS_DE_MEMORIA = (RecordarTool, OlvidarTool)

__all__ = ["TOOLS_DE_MEMORIA", "OlvidarTool", "RecordarTool"]
