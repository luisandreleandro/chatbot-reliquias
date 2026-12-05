"""Límites de la API: peticiones por usuario/IP y tamaño del cuerpo (T4.5).

Se implementan como middleware, **antes** de llegar a los endpoints y por tanto antes de gastar
tokens del modelo o consultar la base de datos. Tres reglas:

- **Cuota** (`RATE_LIMIT_PER_MINUTE`): por `username` cuando la petición trae un token válido
  (la cuota es del usuario, no de la máquina) y por IP cuando no. Al agotarla se responde 429 con
  `Retry-After`. La infraestructura (`/health`, `/ready`) y la documentación quedan **fuera**: un
  orquestador que comprueba la salud no puede consumir la cuota de nadie.
- **Tamaño del cuerpo** (`MAX_BODY_BYTES`): el contrato del chat admite 2000 caracteres, así que un
  cuerpo de megabytes solo puede ser un error o un abuso. Se rechaza por `Content-Length` (413) y,
  si un cliente intenta colar el cuerpo sin declararlo (transferencia troceada), se responde 411:
  esta API es JSON y cualquier cliente normal declara la longitud, mientras que leer un cuerpo de
  tamaño desconocido en memoria es justo lo que se quiere evitar.
- **CORS**: solo los orígenes configurados (`CORS_ORIGINS`), con `Authorization`, `Content-Type` y
  `X-Request-ID` permitidos y `X-Request-ID` expuesto para que el cliente pueda guardar la traza.

La comprobación del token aquí es de **mejor esfuerzo**: solo se usa para elegir la clave de la
cuota. Quien decide si un usuario entra o no sigue siendo la puerta de acceso (`security/gate.py`).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from app.config import Settings
from app.core.auth import decode_token, extraer_token
from app.core.errors import CuerpoDemasiadoGrande, CuerpoSinLongitud, LimiteExcedido
from app.core.ratelimit import LimiteDePeticiones

_registro = structlog.get_logger("app.core.limites")

#: Rutas exentas de cuota: salud y documentación (no consumen nada del bot).
RUTAS_SIN_CUOTA = ("/health", "/ready", "/docs", "/openapi.json", "/redoc")
#: Métodos que se espera que lleven cuerpo.
METODOS_CON_CUERPO = ("POST", "PUT", "PATCH")
CABECERA_TRAZA = "X-Request-ID"


def clave_de_cuota(peticion: Request, settings: Settings) -> str:
    """Clave de la cuota: el `username` del token si es válido y, si no, la IP del cliente."""
    try:
        token = extraer_token(peticion.headers.get("Authorization"))
        claims = decode_token(token, settings)
        return f"u:{claims.username}"
    except Exception:
        # Sin token (o con uno inválido) la cuota es de la IP; el 401 lo pondrá el endpoint.
        cliente = peticion.client
        return f"ip:{cliente.host if cliente else 'desconocida'}"


def registrar_limites(app: FastAPI, settings: Settings) -> None:
    """Instala la cuota por usuario/IP y el límite de tamaño del cuerpo.

    Los valores viven en `app.state` para poder ajustarlos en las pruebas sin reconstruir la
    aplicación (y para poder leerlos en cada petición).
    """
    app.state.limite = LimiteDePeticiones(limite=int(settings.rate_limit_per_minute))
    app.state.max_body_bytes = int(settings.max_body_bytes)

    @app.middleware("http")
    async def _limites(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        ruta = request.url.path
        limite: LimiteDePeticiones = request.app.state.limite
        maximo: int = request.app.state.max_body_bytes

        if request.method in METODOS_CON_CUERPO:
            error = _revisar_tamano(request, maximo)
            if error is not None:
                return error

        if not ruta.startswith(RUTAS_SIN_CUOTA):
            clave = clave_de_cuota(request, settings)
            if not limite.consumir(clave):
                espera = limite.espera(clave)
                _registro.warning("cuota_agotada", clave=clave, ruta=ruta, espera=espera)
                respuesta = Response(
                    content=_cuerpo_de_error(LimiteExcedido()),
                    status_code=429,
                    media_type="application/json",
                )
                respuesta.headers["Retry-After"] = str(espera)
                return respuesta

        return await call_next(request)


def _revisar_tamano(request: Request, maximo: int) -> Response | None:
    """`413` si el cuerpo declarado es demasiado grande (o `411` si no se declara)."""
    declarado = request.headers.get("Content-Length")
    if declarado is None:
        # Sin longitud no se puede comprobar antes de leer: se pide que la declare.
        _registro.warning("cuerpo_sin_longitud", ruta=request.url.path)
        return Response(
            content=_cuerpo_de_error(CuerpoSinLongitud()),
            status_code=411,
            media_type="application/json",
        )
    try:
        tamano = int(declarado)
    except ValueError:
        return Response(
            content=_cuerpo_de_error(CuerpoSinLongitud()),
            status_code=411,
            media_type="application/json",
        )
    if tamano > maximo:
        _registro.warning("cuerpo_demasiado_grande", bytes=tamano, maximo=maximo)
        return Response(
            content=_cuerpo_de_error(CuerpoDemasiadoGrande()),
            status_code=413,
            media_type="application/json",
        )
    return None


def _cuerpo_de_error(exc: Exception) -> bytes:
    """Cuerpo JSON del error, con el mismo formato que el resto de la API."""
    documento = getattr(exc, "como_documento", None)
    if documento is None:  # pragma: no cover - salvaguarda
        return b'{"error": {"code": "ERROR", "message": "Petici\\u00f3n rechazada."}}'
    import json

    return json.dumps(documento(), ensure_ascii=False).encode("utf-8")


def registrar_cors(app: FastAPI, settings: Settings) -> None:
    """CORS para el cliente Angular 20 (solo los orígenes configurados).

    Se registra **después** de los demás middleware para que quede en la capa más externa: así las
    respuestas de error (401, 429, 413) también llevan las cabeceras CORS y el navegador puede
    leerlas en lugar de mostrar un error de red opaco.
    """
    origenes = settings.cors_origins_list
    comodin = "*" in origenes
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origenes,
        # Con `*` el navegador prohíbe enviar credenciales: se desactivan en ese caso.
        allow_credentials=not comodin,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", CABECERA_TRAZA],
        expose_headers=[CABECERA_TRAZA],
        max_age=600,
    )
    if comodin:  # pragma: no cover - configuración no recomendada
        _registro.warning("cors_comodin", detalle="CORS_ORIGINS=* desactiva las credenciales")
