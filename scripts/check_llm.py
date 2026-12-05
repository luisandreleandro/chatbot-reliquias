"""Prueba de humo del cliente del LLM y del prompt del sistema (T3.3/T3.4).

Comprueba contra **Azure OpenAI real** lo que las pruebas unitarias no pueden: que el deployment
acepte exactamente los parámetros que envía `app/llm/client.py` (incluido `reasoning_effort` y el
catálogo de tools) y que el modelo se comporte como espera el agente (pedir una tool cuando falta
un dato, responder en español y ceñirse al formulario activo).

Uso:
    poetry run python -m scripts.check_llm
    poetry run python -m scripts.check_llm --pregunta "¿Cuántos rechazados hay?"
    poetry run python -m scripts.check_llm --sin-tools
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence

from app.agent.prompts import prompt_de_sistema
from app.catalog.service import FormularioInfo
from app.config import get_settings
from app.llm.client import ClienteLLM, RespuestaLLM
from app.tools.registry import construir_registro

FORMULARIO = FormularioInfo(cod_form=1092, nombre="Registro de Comprobantes", prefijo="COM1")
PREGUNTA_POR_DEFECTO = "¿Cuántos comprobantes rechazados hay?"


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Argumentos de línea de comandos."""
    parser = argparse.ArgumentParser(description="Prueba el cliente del LLM y el prompt.")
    parser.add_argument("--pregunta", default=PREGUNTA_POR_DEFECTO)
    parser.add_argument("--sin-tools", action="store_true", help="No envía el catálogo de tools")
    parser.add_argument("--mostrar-prompt", action="store_true", help="Imprime el prompt completo")
    return parser.parse_args(argv)


def _resumir(respuesta: RespuestaLLM) -> str:
    """Resume la respuesta para la consola (sin volcar el prompt entero)."""
    partes = [f"finish_reason={respuesta.finish_reason!r}"]
    if respuesta.contenido:
        partes.append(f"contenido={respuesta.contenido.strip()[:200]!r}")
    if respuesta.llamadas:
        detalle = ", ".join(
            f"{llamada.nombre}({llamada.argumentos})" for llamada in respuesta.llamadas
        )
        partes.append(f"tool_calls=[{detalle}]")
    partes.append(
        f"tokens(prompt={respuesta.tokens_prompt}, completion={respuesta.tokens_completitud})"
    )
    return " | ".join(partes)


async def run(argv: Sequence[str] | None = None) -> int:
    """Ejecuta la comprobación y devuelve el código de salida."""
    args = parse_args(argv)
    settings = get_settings()
    cliente = ClienteLLM(settings)

    if not cliente.configurado:
        print("[FALLO] Faltan AZURE_OPENAI_ENDPOINT / API_KEY / DEPLOYMENT_NAME en el entorno.")
        return 1

    registro = construir_registro(settings)
    tools = [] if args.sin_tools else registro.esquemas_openai()
    sistema = prompt_de_sistema(FORMULARIO)
    if args.mostrar_prompt:
        print("=== PROMPT DEL SISTEMA ===")
        print(sistema)
        print()

    print(f"Deployment: {cliente.deployment} · tools: {len(tools)}")
    print(f"Pregunta: {args.pregunta}\n")

    try:
        respuesta = await cliente.completar(
            [
                {"role": "system", "content": sistema},
                {"role": "user", "content": args.pregunta},
            ],
            tools=tools,
        )
    except Exception as exc:
        print(f"[FALLO] {type(exc).__name__}: {exc}")
        return 1
    finally:
        await cliente.cerrar()

    print(_resumir(respuesta))
    if not respuesta.contenido and not respuesta.llamadas:
        print("[FALLO] El modelo no devolvió contenido ni llamadas a tools.")
        return 1
    print("\n[OK] El deployment acepta la petición del agente.")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Punto de entrada."""
    return asyncio.run(run(argv))


if __name__ == "__main__":
    sys.exit(main())
