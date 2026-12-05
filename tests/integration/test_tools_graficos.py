"""`crear_grafico` contra datos reales: de la tool de datos al PNG guardado (T9.1).

Comprueba la cadena completa de la Fase 9, que es lo que pide US-11: una tool de datos devuelve su
`result_ref`, el gráfico se dibuja **con esos mismos datos** (no con cifras reescritas por el
modelo) y el artefacto queda en disco con dueño. La verdad se recalcula con el repositorio, así que
la prueba no depende de que la base no cambie.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import Engine
from sqlalchemy.ext.asyncio import AsyncSession

from app.artifacts.store import AlmacenDeArtefactos
from app.config import Settings
from app.db.detalle_repo import contar_checklist
from app.security.gate import UserContext, load_user_context
from app.tools.base import EstadoDeTurno, ToolContext
from app.tools.charts.graficos import ArgsCrearGrafico, CrearGraficoTool
from app.tools.registry import ToolRegistry, construir_registro

pytestmark = [pytest.mark.integration]

#: Checklist del 1121: el desglose por resultado es un gráfico natural (US-11).
FORM_CHECKLIST = 1121
CORRELATIVO = "CHV0000000001"
USUARIO = "mleandro@hypergis.pe"


@pytest.fixture
def settings_graficos(settings: Settings, tmp_path: Path) -> Settings:
    """Directorio temporal: la prueba no escribe en el `ARTIFACTS_DIR` del proyecto."""
    return settings.model_copy(update={"artifacts_dir": tmp_path, "vector_enabled": False})


@pytest.fixture
async def ctx(
    sesion_pg: AsyncSession,
    settings_graficos: Settings,
    sqlserver: Engine,
) -> ToolContext:
    """Contexto de turno como el de la API: con motor de SQL Server y almacén de verdad."""
    user_context: UserContext = load_user_context(USUARIO, engine=sqlserver)
    return ToolContext(
        username=USUARIO,
        user_context=user_context,
        settings=settings_graficos,
        engine=sqlserver,
        estado=EstadoDeTurno(cod_form=FORM_CHECKLIST),
        almacen=AlmacenDeArtefactos(sesion_pg, settings_graficos, username=USUARIO),
    )


@pytest.fixture
def registro(settings_graficos: Settings) -> ToolRegistry:
    """Registro con las tools que el modelo vería (datos + gráficos)."""
    return construir_registro(settings_graficos)


async def test_el_grafico_dibuja_los_mismos_datos_que_la_tool(
    ctx: ToolContext, registro: ToolRegistry, sesion_pg: AsyncSession, settings_graficos: Settings
) -> None:
    """Los números del gráfico son los del desglose del checklist, no otros."""
    # 1) La tool de datos: el desglose del checklist (lo que haría el modelo en el turno).
    conteo = await registro.ejecutar(
        "contar_checklist", ctx, {"resultado": "NO CUMPLE", "correlativo": CORRELATIVO}
    )
    assert conteo.ok is True, conteo.error
    referencia = conteo.result_ref
    assert referencia, "el registro guarda el resultado para las tools que lo consumen"

    # 2) La verdad, recalculada con el repositorio (no con la tool de la que sale el gráfico).
    verdad = contar_checklist(
        FORM_CHECKLIST, ctx.username, "NO CUMPLE", correlativo=CORRELATIVO, engine=ctx.engine
    )

    # 3) El gráfico.
    resultado = await CrearGraficoTool().run(
        ctx,
        ArgsCrearGrafico(
            tipo="torta",
            series=[referencia],
            titulo="NO CUMPLE por sección del checklist",
            eje_categorias="Sección",
        ),
    )

    assert resultado.ok is True, resultado.error
    serie = resultado.data["series"][0]
    # El desglose del gráfico es **el mismo** que devuelve el repositorio, etiqueta por etiqueta: si
    # la herramienta hubiera dibujado otra cosa (o inventado categorías), aquí se ve. El objeto del
    # gráfico es el contrato del frontend (D88): `data` son números y `etiquetas`, una por punto.
    assert resultado.data["tipo"] == "pie"
    assert len(serie["etiquetas"]) == len(serie["data"]) == len(verdad.desglose)
    assert dict(zip(serie["etiquetas"], serie["data"], strict=True)) == {
        str(clave): float(valor) for clave, valor in verdad.desglose.items()
    }

    # 4) El artefacto: PNG válido, en disco, con dueño y con el spec guardado.
    artefacto = resultado.artifacts[0]
    assert (artefacto.kind, artefacto.mime) == ("chart", "image/png")
    fila, ruta = await ctx.almacen.abrir(artefacto.id)  # type: ignore[union-attr]
    assert fila.username == ctx.username
    assert ruta.is_file()
    assert ruta.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert fila.meta["especificacion"]["mark"]["type"] == "arc"
    assert fila.titulo == "NO CUMPLE por sección del checklist"

    await sesion_pg.rollback()


async def test_el_grafico_de_un_ranking_por_conteo(
    ctx: ToolContext, registro: ToolRegistry, sesion_pg: AsyncSession
) -> None:
    """Un ranking real (`agrupar_registros`) se dibuja con sus conteos."""
    ranking = await registro.ejecutar("agrupar_registros", ctx, {"campo": "CONTADOR", "limite": 5})
    if not ranking.ok:  # pragma: no cover - depende de que el formulario tenga ese campo
        pytest.skip(f"el formulario no permitió el ranking: {ranking.error}")

    resultado = await CrearGraficoTool().run(
        ctx,
        ArgsCrearGrafico(tipo="barras", series=[ranking.result_ref or ""], titulo="Ranking"),
    )

    assert resultado.ok is True, resultado.error
    serie = resultado.data["series"][0]
    assert dict(zip(serie["etiquetas"], serie["data"], strict=True)) == {
        str(grupo["valor"]): float(grupo["registros"]) for grupo in ranking.data["grupos"]
    }
    await sesion_pg.rollback()
