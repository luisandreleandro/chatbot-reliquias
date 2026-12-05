"""Validación del JWT de FormuFácil (T2.3, `docs/04_SEGURIDAD.md §2`).

El token lo emite `FormuFacil.API` con HMAC-SHA256 y clave simétrica compartida. Se validan
firma, emisor, audiencia y caducidad, y se exige el claim `userid` (clave de negocio).

⚠️ **Compatibilidad verificada el 2026-09-29 con un token real:** `JwtSecurityTokenHandler`
(.NET) escribe en la cabecera el nombre XML-DSig del algoritmo
(`http://www.w3.org/2001/04/xmldsig-more#hmac-sha256`) en lugar de `HS256`, y PyJWT lo rechaza
con `InvalidAlgorithmError`. Por eso la firma se comprueba **aquí de forma explícita** con
`hmac` (aceptando ambos nombres); sin esto, **todos** los tokens de producción darían 401.

Claims que emite .NET: `userid`, `username` (nombre visible), `usercompany`, `isApprover`,
`exp`, `iss`, `aud`. **No** incluye `iat` ni `nbf`, así que no se exigen.

El modo desarrollo (`AUTH_DISABLED=true`) **solo** funciona con `ENV=dev`; la configuración
aborta al arrancar si se activa con `ENV=prod`.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt

from app.config import Settings
from app.core.errors import NoAutenticado

# Nombre estándar y el que emite .NET para el mismo algoritmo (HMAC-SHA256).
ALGORITMO_ESTANDAR = "HS256"
ALGORITMO_DOTNET = "http://www.w3.org/2001/04/xmldsig-more#hmac-sha256"
ALGORITMOS_ACEPTADOS = (ALGORITMO_ESTANDAR, ALGORITMO_DOTNET)

# Tolerancia de reloj entre el emisor (.NET) y este servicio.
TOLERANCIA_RELOJ_SEGUNDOS = 30

ESQUEMA = "bearer"


def _b64url_a_bytes(valor: str) -> bytes:
    """Decodifica base64url sin relleno (formato JWT)."""
    return base64.urlsafe_b64decode(valor + "=" * (-len(valor) % 4))


def _bytes_a_b64url(valor: bytes) -> str:
    """Codifica base64url sin relleno (formato JWT)."""
    return base64.urlsafe_b64encode(valor).rstrip(b"=").decode("ascii")


def _firma_hmac(cabecera_b64: str, payload_b64: str, clave: str) -> bytes:
    """HMAC-SHA256 sobre `header.payload`, que es lo que firma el emisor."""
    mensaje = f"{cabecera_b64}.{payload_b64}".encode("ascii")
    return hmac.new(clave.encode("utf-8"), mensaje, hashlib.sha256).digest()


def verificar_firma(token: str, clave: str) -> dict[str, Any]:
    """Comprueba la firma sin depender del nombre del `alg` y devuelve la cabecera.

    .NET declara `http://www.w3.org/2001/04/xmldsig-more#hmac-sha256`, que PyJWT no reconoce,
    pero el algoritmo es el mismo HMAC-SHA256 con la clave compartida. Calculándolo aquí de
    forma explícita se acepta ese nombre **y** se evita la confusión de algoritmos
    (`alg: none`, `RS256`…): solo pasa un HMAC-SHA256 auténtico.
    """
    partes = token.split(".")
    if len(partes) != 3:
        raise NoAutenticado("El token no tiene el formato esperado.")

    cabecera_b64, payload_b64, firma_b64 = partes
    try:
        cabecera = json.loads(_b64url_a_bytes(cabecera_b64))
        firma = _b64url_a_bytes(firma_b64)
    except (ValueError, binascii.Error) as exc:
        raise NoAutenticado("El token está mal formado.") from exc

    algoritmo = str(cabecera.get("alg", "")) if isinstance(cabecera, dict) else ""
    if algoritmo not in ALGORITMOS_ACEPTADOS:
        raise NoAutenticado("Algoritmo de firma no soportado.")

    if not hmac.compare_digest(_firma_hmac(cabecera_b64, payload_b64, clave), firma):
        raise NoAutenticado("La firma del token no es válida.")

    return cabecera if isinstance(cabecera, dict) else {}


@dataclass(frozen=True, slots=True)
class Claims:
    """Datos útiles del token ya validado."""

    username: str
    es_aprobador: bool
    nombre: str | None = None
    empresa: int | None = None
    #: `isAdmin` del token: rol de administrador del contexto por formulario (RF-26/D82).
    es_admin: bool = False


def _texto(valor: object) -> str | None:
    """Devuelve el claim como texto limpio, o `None`."""
    if valor is None:
        return None
    texto = str(valor).strip()
    return texto or None


def _entero(valor: object) -> int | None:
    """Devuelve el claim como entero, o `None` si no es convertible."""
    try:
        return int(str(valor)) if valor is not None else None
    except (TypeError, ValueError):
        return None


def _booleano(valor: object) -> bool:
    """Claim booleano **estricto**: solo el `True` real (o el texto «true»/«1»/«sí») cuenta.

    El token de .NET trae booleanos JSON, pero `bool("false")` es `True`: un rol que llegara como
    texto no puede convertirse en un rol concedido en silencio (D82).
    """
    if isinstance(valor, bool):
        return valor
    return str(valor).strip().lower() in {"true", "1", "si", "sí"}


def decode_token(token: str, settings: Settings) -> Claims:
    """Valida el token y extrae los claims usados por la aplicación.

    Lanza `NoAutenticado` (401) ante cualquier problema, sin detallar el motivo al cliente.
    """
    if not settings.jwt_key.get_secret_value():
        raise NoAutenticado("El servicio no tiene configurada la clave JWT.")

    verificar_firma(token, settings.jwt_key.get_secret_value())

    try:
        payload = jwt.decode(
            token,
            # La firma ya se comprobó arriba (HMAC-SHA256 con la clave compartida).
            options={
                "verify_signature": False,
                # ⚠️ Con `verify_signature=False`, PyJWT pone estas comprobaciones en `False`
                # por defecto: hay que reactivarlas explícitamente o el token pasaría sin
                # validar caducidad, emisor ni audiencia.
                "verify_exp": True,
                "verify_nbf": True,
                "verify_iat": True,
                "verify_aud": True,
                "verify_iss": True,
                "require": ["exp", "iss", "aud"],
            },
            audience=settings.jwt_audience,
            issuer=settings.jwt_issuer,
            leeway=TOLERANCIA_RELOJ_SEGUNDOS,
        )
    except jwt.ExpiredSignatureError as exc:
        raise NoAutenticado("El token ha caducado.") from exc
    except jwt.InvalidTokenError as exc:
        raise NoAutenticado(f"Token inválido ({type(exc).__name__}).") from exc

    if not isinstance(payload, dict):  # pragma: no cover - salvaguarda de tipos
        raise NoAutenticado("El token no tiene un payload válido.")

    username = _texto(payload.get("userid")) or _texto(payload.get("sub"))
    if username is None:
        raise NoAutenticado("El token no contiene el usuario (claim 'userid').")

    return Claims(
        username=username,
        es_aprobador=bool(payload.get("isApprover", False)),
        nombre=_texto(payload.get("username")),
        empresa=_entero(payload.get("usercompany")),
        es_admin=_booleano(payload.get("isAdmin")),
    )


def extraer_token(cabecera_authorization: str | None) -> str:
    """Extrae el token de `Authorization: Bearer <token>`."""
    if not cabecera_authorization:
        raise NoAutenticado("Falta la cabecera Authorization.")

    valor = cabecera_authorization.strip()
    esquema, _, resto = valor.partition(" ")
    if esquema.lower() != ESQUEMA:
        raise NoAutenticado("La cabecera Authorization debe usar el esquema Bearer.")

    token = resto.strip()
    if not token:
        raise NoAutenticado("La cabecera Authorization no incluye el token.")
    return token


def payload_como_emite_dotnet(
    username: str,
    settings: Settings,
    *,
    nombre: str = "Usuario de prueba",
    empresa: int = 1,
    es_aprobador: bool = False,
    es_admin: bool = False,
    minutos: int = 60,
) -> dict[str, Any]:
    """Construye un payload con **exactamente** los claims que emite la API .NET.

    Se usa en las pruebas y en `scripts.make_token`, de modo que el token de desarrollo sea
    intercambiable con el real (mismos claims y mismo `alg`, sin `iat` ni `nbf`).
    """
    ahora = datetime.now(UTC)
    return {
        "userid": username,
        "username": nombre,
        "usercompany": empresa,
        "isApprover": es_aprobador,
        "isAdmin": es_admin,
        "exp": int((ahora + timedelta(minutes=minutos)).timestamp()),
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
    }


def firmar(
    payload: Mapping[str, Any],
    settings: Settings,
    *,
    algoritmo: str = ALGORITMO_DOTNET,
) -> str:
    """Firma un payload con la clave configurada (script `make_token`, pruebas)."""
    clave = settings.jwt_key.get_secret_value()
    if not clave:
        raise NoAutenticado("Falta JWT_KEY en el entorno.")

    cabecera_b64 = _bytes_a_b64url(
        json.dumps({"alg": algoritmo, "typ": "JWT"}, separators=(",", ":")).encode()
    )
    payload_b64 = _bytes_a_b64url(json.dumps(dict(payload), separators=(",", ":")).encode())
    firma = _firma_hmac(cabecera_b64, payload_b64, clave)
    return f"{cabecera_b64}.{payload_b64}.{_bytes_a_b64url(firma)}"
