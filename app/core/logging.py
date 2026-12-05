"""Logging estructurado (JSON) con **redacción de secretos** (T4.4).

Regla de `04_SEGURIDAD`: los secretos no se imprimen ni se registran. Aquí eso se aplica en **un
único sitio**, por el que pasan todos los eventos de la aplicación (structlog):

- cualquier clave que parezca secreta (`JWT_KEY`, `PG_DSN`, `*_API_KEY`, `password`, `token`,
  `authorization`…) se sustituye por `***`, también si viene anidada en un diccionario o en una
  lista (los parámetros de una tool llegan así);
- los valores tipo `SecretStr` se reducen a `***`;
- las credenciales dentro de una URL (`postgresql://usuario:clave@host`) se tapan, porque una DSN
  puede colarse dentro de un mensaje de error de un driver.

En desarrollo se imprime en consola (legible); en producción, **una línea JSON por evento** para
que la recoja el colector de logs. La redacción se aplica en los dos modos.
"""

from __future__ import annotations

import re
from collections.abc import MutableMapping
from typing import Any

import structlog
from pydantic import SecretStr

from app.config import SECRET_FIELD_NAMES, Settings

#: Lo que se escribe en lugar del valor real.
TAPADO = "***"

#: Palabras que hacen sospechosa a una clave (en minúsculas y comparadas por contenido).
PALABRAS_SENSIBLES: tuple[str, ...] = (
    *sorted({nombre.lower() for nombre in SECRET_FIELD_NAMES}),
    "api_key",
    "apikey",
    "authorization",
    "bearer",
    "clave",
    "contraseña",
    "dsn",
    "password",
    "secret",
    "token",
)

#: Credenciales embebidas en una URL: `esquema://usuario:clave@host`.
_CREDENCIALES_EN_URL = re.compile(
    r"(?P<esquema>[a-z0-9+.\-]+://)[^/\s:@]+:[^/\s@]+@", re.IGNORECASE
)

#: Cuántos caracteres del mensaje de un fallo se registran (T9.10).
LARGO_MAXIMO_ERROR = 200


def detalle_del_error(exc: BaseException) -> str:
    """Mensaje de un fallo, **acotado**, para el log (T9.10).

    Medido el 2026-09-30: registrar solo el **nombre** de la excepción (`ImportError`) deja un turno
    caído sin diagnóstico —costó una hora de búsqueda— y deja al usuario con un error que nadie
    puede explicar. El texto va normalizado (sin saltos de línea) y acotado; al registrarlo pasa
    por la redacción de secretos como cualquier otro valor.
    """
    texto = " ".join(str(exc).split())
    return (texto or type(exc).__name__)[:LARGO_MAXIMO_ERROR]


def es_clave_sensible(clave: str) -> bool:
    """¿El nombre de este campo delata que su valor es un secreto?"""
    limpia = clave.lower().replace("-", "_")
    return any(palabra in limpia for palabra in PALABRAS_SENSIBLES)


def redactar(valor: Any, *, clave: str | None = None) -> Any:
    """Devuelve el valor con los secretos tapados (recorre diccionarios, listas y tuplas)."""
    if (
        clave is not None
        and es_clave_sensible(clave)
        and not isinstance(valor, (dict, list, tuple))
    ):
        return TAPADO
    if isinstance(valor, SecretStr):
        return TAPADO
    if isinstance(valor, str):
        return _CREDENCIALES_EN_URL.sub(rf"\g<esquema>{TAPADO}@{TAPADO}", valor)
    if isinstance(valor, dict):
        return {str(k): redactar(v, clave=str(k)) for k, v in valor.items()}
    if isinstance(valor, (list, tuple)):
        return [redactar(elemento) for elemento in valor]
    return valor


def procesador_de_redaccion(
    _logger: Any, _nombre: str, evento: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    """Processor de structlog: tapa los secretos de **cada** evento antes de renderizarlo."""
    for clave, valor in list(evento.items()):
        evento[clave] = redactar(valor, clave=clave)
    return evento


def _nivel(settings: Settings) -> int:
    """Nivel numérico para el filtro de structlog (por defecto INFO)."""
    nombre = (settings.log_level or "INFO").upper()
    import logging

    return getattr(logging, nombre, logging.INFO)


def configurar_logging(settings: Settings) -> None:
    """Configura structlog para todo el proceso (idempotente)."""
    renderizador: Any = (
        structlog.dev.ConsoleRenderer(colors=False)
        if settings.is_dev
        else structlog.processors.JSONRenderer()
    )
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            procesador_de_redaccion,
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            renderizador,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(_nivel(settings)),
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )


def vincular_request_id(request_id: str) -> None:
    """Ata el identificador de la petición a los eventos del hilo/bucle actual."""
    structlog.contextvars.bind_contextvars(request_id=request_id)


def request_id_actual() -> str | None:
    """Identificador de la petición en curso (lo pone el middleware de `main.py`)."""
    valor = structlog.contextvars.get_contextvars().get("request_id")
    return str(valor) if valor else None


def limpiar_contexto() -> None:
    """Olvida el contexto del evento (fin de la petición)."""
    structlog.contextvars.clear_contextvars()
