"""Tools de **gráficos** (Fase 9, `capability="chart"`).

Viven aparte de `app/tools/data/` porque no tocan SQL Server: consumen resultados de otras tools
**por referencia** (`result_ref` del estado del turno) y producen un artefacto. El registro las
filtra por capacidad (`TOOLS_ENABLED`), así que un despliegue sin el grupo de dependencias `chart`
simplemente no las ofrece al modelo.

Importar este paquete **registra** las tools en `REGISTRO_POR_DEFECTO` (lo hace el decorador
`@herramienta`), que es lo que usa `construir_registro()`.
"""

from __future__ import annotations

from app.tools.charts.graficos import CrearGraficoTool

#: Las tools de gráficos (T9.1; la exportación de datos llega en T9.2).
TOOLS_DE_GRAFICOS = (CrearGraficoTool,)

__all__ = ["TOOLS_DE_GRAFICOS", "CrearGraficoTool"]
