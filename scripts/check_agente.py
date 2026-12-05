"""Ejecuta un turno completo del agente contra Azure OpenAI y SQL Server reales (T3.4/T3.5).

Es la prueba de humo del camino completo: prompt → modelo → tools (SQL parametrizado con el
`username` del JWT) → observaciones → respuesta. Sirve para validar el bucle con componentes
reales antes de correr el golden set completo.

Uso:
    poetry run python -m scripts.check_agente
    poetry run python -m scripts.check_agente --pregunta "¿Cuántos rechazados hay?"
    poetry run python -m scripts.check_agente --username RUBEN.ROJO@MACONED.COM --cod-form 1092
    poetry run python -m scripts.check_agente --pregunta "¿capital de Francia?"   # debe rechazar

El gráfico (T9.1) se prueba de la misma forma; el turno recibe un almacén real:

    poetry run python -m scripts.check_agente --cod-form 1121 \\
        --pregunta "Hazme un gráfico del desglose de CUMPLE, NO CUMPLE y NO APLICA"
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence

from app.agent.runtime import AgenteRuntime, ResultadoTurno
from app.artifacts.store import AlmacenDeArtefactos
from app.config import get_settings
from app.db.mssql import dispose_engine, get_engine
from app.db.pg import dispose_pg, sesion_de_pg
from app.llm.client import ClienteLLM
from app.security.gate import load_user_context
from app.tools.base import EstadoDeTurno, ToolContext
from app.tools.registry import construir_registro

PREGUNTA_POR_DEFECTO = "¿Cuántos comprobantes rechazados hay?"


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Argumentos de línea de comandos."""
    parser = argparse.ArgumentParser(
        description="Turno completo del agente contra servicios reales."
    )
    parser.add_argument("--pregunta", default=PREGUNTA_POR_DEFECTO)
    parser.add_argument("--username", default=None, help="Por defecto, DEV_USERNAME del .env")
    parser.add_argument("--cod-form", type=int, default=1092)
    return parser.parse_args(argv)


def _informe(resultado: ResultadoTurno) -> str:
    """Resumen del turno para la consola."""
    lineas = [f"\nRESPUESTA: {resultado.respuesta}"]
    if resultado.tool_calls:
        lineas.append("Herramientas:")
        for llamada in resultado.tool_calls:
            estado = "OK" if llamada.ok else f"FALLO ({llamada.error})"
            referencia = f" · ref {llamada.referencia}" if llamada.referencia else ""
            lineas.append(f"  - {llamada.nombre}: {estado} · {llamada.ms} ms{referencia}")
    lineas.append(
        f"Iteraciones: {resultado.iteraciones} · tokens(prompt="
        f"{resultado.tokens_prompt}, completion={resultado.tokens_completitud})"
    )
    if resultado.artifacts:
        lineas.append(
            "Artefactos: "
            + ", ".join(
                f"{artefacto.kind} {artefacto.mime} {artefacto.url or artefacto.id}"
                for artefacto in resultado.artifacts
            )
        )
    for grafico in resultado.graficos:
        series = "; ".join(
            f"{serie['titulo']} [{', '.join(str(v) for v in serie['data'])}]"
            for serie in grafico["series"]
        )
        lineas.append(f"Gráfico: {grafico['tipo']} «{grafico['titulo']}» · {series}")
    if resultado.detuvo_por_limite:
        lineas.append("⚠️ Se agotaron las iteraciones sin respuesta final.")
    return "\n".join(lineas)


async def run(argv: Sequence[str] | None = None) -> int:
    """Ejecuta un turno y devuelve el código de salida."""
    args = parse_args(argv)
    settings = get_settings()
    username = args.username or settings.dev_username

    cliente = ClienteLLM(settings)
    if not cliente.configurado:
        print("[FALLO] Faltan AZURE_OPENAI_ENDPOINT / API_KEY / DEPLOYMENT_NAME en el entorno.")
        return 1

    engine = get_engine(settings)
    try:
        contexto_usuario = load_user_context(username, engine=engine)
        if not contexto_usuario.puede_consultar(args.cod_form):
            disponibles = [f.cod_form for f in contexto_usuario.formularios]
            print(
                f"[FALLO] {username} no tiene el formulario {args.cod_form}. Tiene: {disponibles}"
            )
            return 1

        registro = construir_registro(settings)
        runtime = AgenteRuntime(settings, cliente=cliente, registro=registro)

        print(f"Usuario: {username} · formulario: {args.cod_form}")
        print(f"Tools disponibles: {len(registro.disponibles())}")
        print(f"Pregunta: {args.pregunta}")

        # El almacén necesita sesión de PostgreSQL: sin él `crear_grafico` rechaza la llamada,
        # porque no puede anunciar una imagen que después nadie podría descargar (D86).
        async with sesion_de_pg(settings) as sesion_pg:
            ctx = ToolContext(
                username=username,
                user_context=contexto_usuario,
                settings=settings,
                engine=engine,
                estado=EstadoDeTurno(),
                request_id="check-agente",
                almacen=AlmacenDeArtefactos(sesion_pg, settings, username=username),
            )
            resultado = await runtime.responder(args.pregunta, ctx, cod_form=args.cod_form)
    except Exception as exc:
        print(f"[FALLO] {type(exc).__name__}: {exc}")
        return 1
    finally:
        await cliente.cerrar()
        dispose_engine()
        await dispose_pg()

    print(_informe(resultado))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Punto de entrada."""
    return asyncio.run(run(argv))


if __name__ == "__main__":
    sys.exit(main())
