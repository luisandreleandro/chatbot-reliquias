"""Middleware de traza: un `request_id` por petición (T4.4).

Cada petición recibe un identificador (el del cliente si lo manda en `X-Request-ID`, o uno nuevo).
Sirve para tres cosas:

- **correlacionar**: el mismo identificador viaja al log, a la respuesta y a `auditoria_tool`, así
  que un usuario puede reportar un problema con un `request_id` y se puede reconstruir el turno
  entero (qué tools se ejecutaron, con qué parámetros y cuánto tardaron);
- **responder**: se devuelve en la cabecera `X-Request-ID` para que el cliente lo guarde;
- **limpiar**: al terminar se borra el contexto del evento, de modo que el identificador de una
  petición no se filtre a los logs de la siguiente (los hilos del *pool* se reutilizan).
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response

from app.core.logging import limpiar_contexto, vincular_request_id

CABECERA = "X-Request-ID"
#: Tope defensivo: el identificador que manda el cliente se copia en logs y en la respuesta.
MAX_LONGITUD = 64


def request_id_de(peticion: Request) -> str:
    """Identificador de la petición: el de la cabecera (saneado) o uno nuevo."""
    crudo = peticion.headers.get(CABECERA) or peticion.headers.get("X-Correlation-ID")
    if crudo:
        limpio = "".join(caracter for caracter in crudo if caracter.isalnum() or caracter in "-_.")
        if limpio:
            return limpio[:MAX_LONGITUD]
    return uuid.uuid4().hex


def registrar_middleware_de_traza(app: FastAPI) -> None:
    """Instala el middleware de `request_id` (traza + limpieza del contexto)."""

    @app.middleware("http")
    async def _traza(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        identificador = request_id_de(request)
        vincular_request_id(identificador)
        request.state.request_id = identificador
        try:
            respuesta = await call_next(request)
        finally:
            limpiar_contexto()
        respuesta.headers[CABECERA] = identificador
        return respuesta

    app.state.traza_registrada = True
