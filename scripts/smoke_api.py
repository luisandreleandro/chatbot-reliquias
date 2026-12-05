"""Prueba de humo de la API desplegada (T5.3): salud, alcance y un turno real.

Se ejecuta **contra una API en marcha** (contenedor o proceso local) y comprueba lo mínimo para
decir «el despliegue funciona»:

1. `/health` responde (liveness) — espera con reintentos, porque un contenedor tarda en arrancar;
2. `/ready` con un token de prueba: SQL Server, PostgreSQL y el modelo disponibles (si falta algo,
   503);
3. un turno real de `/v1/chat`: el agente consulta la base y responde.

El token lo firma con la `JWT_KEY` del entorno (el mismo mecanismo que `scripts.make_token`), así
que sirve justo después de un despliegue, cuando todavía no hay un token de la aplicación .NET.

Uso:
    python -m poetry run python -m scripts.smoke_api
    python -m poetry run python -m scripts.smoke_api --url http://localhost:8000 --cod-form 1092
"""

from __future__ import annotations

import argparse
import time
from collections.abc import Sequence

import httpx

from app.config import get_settings
from app.core.auth import ALGORITMO_DOTNET, firmar, payload_como_emite_dotnet
from app.core.consola import preparar_consola

#: Pregunta inocua y barata: un conteo del formulario activo.
PREGUNTA = "¿cuántos registros hay en total?"


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Argumentos de línea de comandos."""
    parser = argparse.ArgumentParser(description="Prueba de humo de la API del chatbot.")
    parser.add_argument("--url", default="http://127.0.0.1:8000", help="Base de la API")
    parser.add_argument("--cod-form", dest="cod_form", type=int, default=1092)
    parser.add_argument("--username", default=None, help="Por defecto, DEV_USERNAME del .env")
    parser.add_argument(
        "--espera", type=int, default=90, help="Segundos a esperar a que la API responda"
    )
    parser.add_argument(
        "--pregunta",
        default=None,
        help=(
            "Pregunta del turno real (por defecto, un conteo). Sirve para comprobar la resolución "
            'de un campo concreto: `--pregunta "¿hasta cuándo tengo para pagar COM1000000011?"`'
        ),
    )
    return parser.parse_args(argv)


def esperar_salud(cliente: httpx.Client, *, segundos: int) -> bool:
    """Espera a que `/health` responda (el contenedor puede estar arrancando)."""
    limite = time.monotonic() + segundos
    while time.monotonic() < limite:
        try:
            respuesta = cliente.get("/health", timeout=5)
            if respuesta.status_code == 200:
                print(f"[ok]   /health -> {respuesta.json()}")
                return True
        except httpx.HTTPError:
            pass
        time.sleep(2)
    print(f"[FALLO] /health no respondió en {segundos} s")
    return False


def comprobar_ready(cliente: httpx.Client, cabeceras: dict[str, str]) -> bool:
    """`/ready`: ¿puede atender consultas ahora mismo?"""
    respuesta = cliente.get("/ready", headers=cabeceras, timeout=30)
    if respuesta.status_code != 200:
        print(f"[FALLO] /ready → {respuesta.status_code} {respuesta.text[:200]}")
        return False
    documento = respuesta.json()
    print(f"[ok]   /ready -> {documento['status']} | checks={documento['checks']}")
    if documento.get("degradado"):
        print("[aviso] memoria vectorial degradada (Qdrant o embeddings no disponibles)")
    return True


def comprobar_chat(
    cliente: httpx.Client,
    cabeceras: dict[str, str],
    *,
    cod_form: int,
    pregunta: str = PREGUNTA,
) -> bool:
    """Un turno real: el agente debe consultar la base y responder con datos."""
    inicio = time.perf_counter()
    respuesta = cliente.post(
        "/v1/chat",
        headers=cabeceras,
        json={"cod_form": cod_form, "message": pregunta},
        timeout=180,
    )
    segundos = time.perf_counter() - inicio
    if respuesta.status_code != 200:
        print(f"[FALLO] /v1/chat → {respuesta.status_code} {respuesta.text[:300]}")
        return False

    documento = respuesta.json()
    tools = ", ".join(
        f"{llamada['name']}({'ok' if llamada['ok'] else llamada['error']})"
        for llamada in documento["tool_calls"]
    )
    print(f"[ok]   /v1/chat → {documento['answer']}")
    traza = documento["request_id"]
    print(f"       tools: {tools or 'ninguna'} | {segundos:.1f} s | request_id={traza}")
    return bool(documento["answer"].strip())


def main(argv: Sequence[str] | None = None) -> int:
    """Ejecuta las tres comprobaciones y devuelve el código de salida."""
    preparar_consola()
    args = parse_args(argv)
    settings = get_settings()
    username = args.username or settings.dev_username
    token = firmar(
        payload_como_emite_dotnet(username, settings, minutos=15),
        settings,
        algoritmo=ALGORITMO_DOTNET,
    )
    cabeceras = {"Authorization": f"Bearer {token}"}
    print(f"API: {args.url} | usuario: {username} | formulario: {args.cod_form}")

    with httpx.Client(base_url=args.url) as cliente:
        if not esperar_salud(cliente, segundos=int(args.espera)):
            return 1
        listo = comprobar_ready(cliente, cabeceras)
        chat = comprobar_chat(
            cliente,
            cabeceras,
            cod_form=args.cod_form,
            pregunta=args.pregunta or PREGUNTA,
        )

    if listo and chat:
        print("\nPrueba de humo OK")
        return 0
    print("\nPrueba de humo con fallos")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
