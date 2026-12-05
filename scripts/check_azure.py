"""Verificación manual de Azure OpenAI (T0.4).

Hace llamadas reales al *deployment* configurado para descubrir qué parámetros acepta el
modelo (la familia de razonamiento suele rechazar `temperature` y exigir
`max_completion_tokens`). **Nunca imprime la clave.**

Uso:
    poetry run python -m scripts.check_azure

Los resultados se registran en `docs/08_DECISIONES.md` (D8).
"""

from __future__ import annotations

import asyncio
import sys
from typing import Any

from openai import AsyncAzureOpenAI

from app.config import get_settings

PROMPT_SIMPLE = "Responde únicamente con la palabra OK."

TOOL_DEMO: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "contar_registros",
            "description": "Cuenta registros de un formulario que cumplen un filtro.",
            "parameters": {
                "type": "object",
                "properties": {
                    "cod_form": {"type": "integer", "description": "Código del formulario"},
                    "estado": {"type": "string", "description": "Estado del registro"},
                },
                "required": ["cod_form"],
                "additionalProperties": False,
            },
        },
    }
]

PROMPT_TOOLS = "¿Cuántos registros rechazados tiene el formulario 1092?"


def _describe(response: Any) -> str:
    """Resume la respuesta del modelo para la consola."""
    choice = response.choices[0]
    message = choice.message
    parts = [f"finish_reason={choice.finish_reason!r}"]
    if message.content:
        parts.append(f"content={message.content.strip()[:120]!r}")
    if getattr(message, "tool_calls", None):
        nombres = [call.function.name for call in message.tool_calls]
        partes_args = [call.function.arguments for call in message.tool_calls]
        parts.append(f"tool_calls={nombres} args={partes_args}")
    usage = getattr(response, "usage", None)
    if usage is not None:
        parts.append(f"tokens(prompt={usage.prompt_tokens}, completion={usage.completion_tokens})")
    return " | ".join(parts)


async def _intentar(client: AsyncAzureOpenAI, etiqueta: str, **kwargs: Any) -> bool:
    """Ejecuta una llamada y reporta si el modelo acepta los parámetros indicados."""
    try:
        response = await client.chat.completions.create(**kwargs)
    except Exception as exc:
        mensaje = str(exc).replace("\n", " ")[:300]
        print(f"  [RECHAZADO] {etiqueta}: {type(exc).__name__}: {mensaje}")
        return False
    print(f"  [OK] {etiqueta}: {_describe(response)}")
    return True


async def run() -> int:
    """Ejecuta la batería de comprobaciones."""
    settings = get_settings()
    deployment = settings.azure_openai_deployment_name
    api_key = settings.azure_openai_api_key.get_secret_value()

    if not (settings.azure_openai_endpoint and api_key and deployment):
        print("[FALLO] Faltan AZURE_OPENAI_ENDPOINT / API_KEY / DEPLOYMENT_NAME en el entorno.")
        return 1

    print(f"Endpoint: {settings.azure_openai_endpoint}")
    print(f"Deployment: {deployment} (modelo declarado: {settings.azure_openai_model})")
    print(f"API version: {settings.azure_openai_api_version}")

    client = AsyncAzureOpenAI(
        azure_endpoint=settings.azure_openai_endpoint,
        api_key=api_key,
        api_version=settings.azure_openai_api_version,
    )

    mensajes: list[dict[str, Any]] = [{"role": "user", "content": PROMPT_SIMPLE}]

    print("\n1) Parámetros aceptados por el modelo:")
    acepta_minimo = await _intentar(
        client, "chat mínimo (solo model+messages)", model=deployment, messages=mensajes
    )
    acepta_max_completion = await _intentar(
        client,
        "max_completion_tokens=64",
        model=deployment,
        messages=mensajes,
        max_completion_tokens=64,
    )
    await _intentar(
        client,
        "temperature=0.2",
        model=deployment,
        messages=mensajes,
        temperature=0.2,
    )
    await _intentar(
        client,
        "reasoning_effort=low",
        model=deployment,
        messages=mensajes,
        max_completion_tokens=64,
        reasoning_effort="low",
    )

    print("\n2) Tool calling:")
    acepta_tools = await _intentar(
        client,
        "tools + tool_choice=auto",
        model=deployment,
        messages=[{"role": "user", "content": PROMPT_TOOLS}],
        tools=TOOL_DEMO,
        tool_choice="auto",
    )

    await client.close()

    print("\nResumen (para docs/08_DECISIONES.md D8):")
    print(f"  chat básico:            {'OK' if acepta_minimo else 'FALLO'}")
    print(f"  max_completion_tokens:  {'OK' if acepta_max_completion else 'FALLO'}")
    print(f"  tool calling:           {'OK' if acepta_tools else 'FALLO'}")

    if not acepta_minimo:
        print("\n[FALLO] El deployment no respondió ni con la llamada mínima.")
        return 1
    if not acepta_tools:
        print("\n[FALLO] El deployment no soportó tool calling (requisito del agente).")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(run()))
