"""Genera y verifica JWT compatibles con los de FormuFácil (T2.3).

Sirve para **probar manualmente** la API cuando no se dispone de un token de la aplicación
.NET. El token que genera es **intercambiable** con el real: mismos claims (`userid`,
`username`, `usercompany`, `isApprover`, `exp`, `iss`, `aud`) y el mismo nombre de algoritmo
en la cabecera (`http://www.w3.org/2001/04/xmldsig-more#hmac-sha256`), que es lo que emite
`JwtSecurityTokenHandler`.

Uso:
    poetry run python -m scripts.make_token
    poetry run python -m scripts.make_token --username mochoa@agmr.ca --curl
    poetry run python -m scripts.make_token --algoritmo hs256
    poetry run python -m scripts.make_token --verificar "<token de la API .NET>"

**Nunca imprime la clave** con la que firma.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from app.config import get_settings
from app.core.auth import (
    ALGORITMO_DOTNET,
    ALGORITMO_ESTANDAR,
    decode_token,
    firmar,
    payload_como_emite_dotnet,
)
from app.core.errors import ApiError


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Argumentos de línea de comandos."""
    parser = argparse.ArgumentParser(description="Genera un JWT de prueba.")
    parser.add_argument("--username", default=None, help="Por defecto, DEV_USERNAME del .env")
    parser.add_argument("--nombre", default="Usuario de prueba")
    parser.add_argument("--empresa", type=int, default=1)
    parser.add_argument("--minutos", type=int, default=60, help="Vigencia del token")
    parser.add_argument("--aprobador", action="store_true", help="Marca el claim isApprover")
    parser.add_argument(
        "--admin", action="store_true", help="Marca el claim isAdmin (administra el contexto)"
    )
    parser.add_argument("--curl", action="store_true", help="Imprime un comando curl de ejemplo")
    parser.add_argument("--url", default="http://127.0.0.1:8000", help="Base para el ejemplo curl")
    parser.add_argument(
        "--cod-form",
        dest="cod_form",
        type=int,
        default=1092,
        help="Formulario del ejemplo curl del chat (T4.4)",
    )
    parser.add_argument(
        "--verificar",
        default=None,
        help="Valida este token (útil para comprobar uno emitido por la API .NET)",
    )
    parser.add_argument(
        "--algoritmo",
        choices=["dotnet", "hs256"],
        default="dotnet",
        help="Nombre del algoritmo en la cabecera (por defecto, el que emite .NET)",
    )
    return parser.parse_args(argv)


def verificar(token: str) -> int:
    """Valida un token con la configuración actual y muestra sus claims."""
    settings = get_settings()
    print(f"Emisor/audiencia esperados: {settings.jwt_issuer} / {settings.jwt_audience}")
    try:
        claims = decode_token(token.strip(), settings)
    except ApiError as exc:
        print(f"[RECHAZADO] {exc.code}: {exc.message}")
        return 1

    print("[VÁLIDO]")
    print(f"  username      = {claims.username}")
    print(f"  nombre        = {claims.nombre}")
    print(f"  empresa       = {claims.empresa}")
    print(f"  es_aprobador  = {claims.es_aprobador}")
    print(f"  es_admin      = {claims.es_admin}")
    return 0


def crear_token(
    username: str,
    *,
    nombre: str = "Usuario de prueba",
    empresa: int = 1,
    minutos: int = 60,
    es_aprobador: bool = False,
    es_admin: bool = False,
    algoritmo: str = ALGORITMO_DOTNET,
) -> str:
    """Firma un token con los mismos claims y cabecera que emite la API .NET."""
    settings = get_settings()
    payload = payload_como_emite_dotnet(
        username,
        settings,
        nombre=nombre,
        empresa=empresa,
        es_aprobador=es_aprobador,
        es_admin=es_admin,
        minutos=minutos,
    )
    return firmar(payload, settings, algoritmo=algoritmo)


def main(argv: Sequence[str] | None = None) -> int:
    """Punto de entrada."""
    args = parse_args(argv)
    if args.verificar:
        return verificar(args.verificar)

    settings = get_settings()
    username = args.username or settings.dev_username
    if not username:
        print("[FALLO] Indica --username o define DEV_USERNAME en el .env.")
        return 1

    algoritmo = ALGORITMO_DOTNET if args.algoritmo == "dotnet" else ALGORITMO_ESTANDAR
    token = crear_token(
        username,
        nombre=args.nombre,
        empresa=args.empresa,
        minutos=args.minutos,
        es_aprobador=args.aprobador,
        es_admin=args.admin,
        algoritmo=algoritmo,
    )

    print(f"Usuario: {username}")
    print(f"Emisor/audiencia: {settings.jwt_issuer} / {settings.jwt_audience}")
    print(f"Vigencia: {args.minutos} minutos · algoritmo: {algoritmo}")
    print("\nToken:")
    print(token)

    if args.curl:
        print("\nPrueba manual:")
        print(f'  curl -H "Authorization: Bearer {token}" {args.url}/v1/me')
        print("\n  Preguntar al agente (T4.4):")
        print(
            f"  curl -s -X POST {args.url}/v1/chat \\\n"
            f'    -H "Authorization: Bearer {token}" \\\n'
            '    -H "Content-Type: application/json" \\\n'
            f'    -d \'{{"cod_form": {args.cod_form}, "message": "¿cuántos registros hay?"}}\''
        )
        print("\n  Y en directo (SSE):")
        print('    añade "stream": true al cuerpo y usa  curl -N  para ver los eventos')

    return 0


if __name__ == "__main__":
    sys.exit(main())
