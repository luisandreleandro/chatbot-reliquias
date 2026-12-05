"""Errores de la API con formato uniforme `{error: {code, message}}` (02_DISENO §6).

Los códigos son estables: el front (Angular 20) puede reaccionar a ellos sin leer el mensaje.
Nunca se expone la traza ni datos internos al cliente.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse


class ApiError(Exception):
    """Error de negocio con código estable y estado HTTP asociado."""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code

    def como_documento(self) -> dict[str, Any]:
        """Cuerpo JSON de la respuesta de error."""
        return {"error": {"code": self.code, "message": self.message}}


class NoAutenticado(ApiError):
    """Token ausente, inválido o caducado (401)."""

    def __init__(self, message: str = "Token de acceso ausente o inválido.") -> None:
        super().__init__("NO_AUTENTICADO", message, 401)


class SinAccesoAlBot(ApiError):
    """Usuario válido pero sin `cUsaChatbot='1'` en ningún formulario (403)."""

    def __init__(self, message: str = "No tienes acceso al asistente.") -> None:
        super().__init__("SIN_ACCESO", message, 403)


class FormularioNoHabilitado(ApiError):
    """El formulario pedido no está habilitado para este usuario (403)."""

    def __init__(self, cod_form: int) -> None:
        super().__init__(
            "FORMULARIO_NO_HABILITADO",
            f"No tienes acceso al formulario {cod_form}.",
            403,
        )


class SinRolAdministrador(ApiError):
    """El usuario no tiene el rol de administrador del contexto (403, RF-26/D82).

    El rol sale del claim `isAdmin` del JWT, no del cuerpo de la petición: un cliente no puede
    concedérselo.
    """

    def __init__(self, message: str = "No tienes permisos de administrador.") -> None:
        super().__init__("SIN_ROL_ADMINISTRADOR", message, 403)


class ErrorDeContexto(ApiError):
    """El contexto enviado no cumple las reglas de la administración (400, RF-26).

    El mensaje es el del validador (`app.catalog.contexto`), que explica **qué** se rechaza para
    que quien lo escribió pueda corregirlo.
    """

    def __init__(self, message: str) -> None:
        super().__init__("CONTEXTO_INVALIDO", message, 400)


class LimiteExcedido(ApiError):
    """Demasiadas peticiones (429)."""

    def __init__(self, message: str = "Demasiadas peticiones; inténtalo más tarde.") -> None:
        super().__init__("LIMITE_EXCEDIDO", message, 429)


class CuerpoDemasiadoGrande(ApiError):
    """El cuerpo de la petición supera `MAX_BODY_BYTES` (413)."""

    def __init__(self, message: str = "El cuerpo de la petición es demasiado grande.") -> None:
        super().__init__("CUERPO_DEMASIADO_GRANDE", message, 413)


class CuerpoSinLongitud(ApiError):
    """El cuerpo no declara su longitud, así que no se puede comprobar antes de leerlo (411).

    Esta API es JSON: cualquier cliente normal envía `Content-Length`. Leer un cuerpo de tamaño
    desconocido es precisamente lo que el límite quiere evitar, así que se pide que lo declare.
    """

    def __init__(self, message: str = "Indica la longitud del cuerpo (Content-Length).") -> None:
        super().__init__("CUERPO_SIN_LONGITUD", message, 411)


class ErrorDependencia(ApiError):
    """Fallo de SQL Server o del LLM (502)."""

    def __init__(self, message: str = "Un servicio interno no está disponible.") -> None:
        super().__init__("DEPENDENCIA_NO_DISPONIBLE", message, 502)


class NoEncontrado(ApiError):
    """El recurso pedido no existe o no es del usuario (404).

    No se distingue «no existe» de «no es tuyo»: es lo mismo que hacen las funciones de SQL
    del alcance por registro (D36) y evita revelar qué identificadores existen.
    """

    def __init__(self, message: str = "No tengo guardado eso.") -> None:
        super().__init__("NO_ENCONTRADO", message, 404)


class PeticionRechazada(ApiError):
    """El proveedor del LLM bloqueó la petición por política de contenido (400).

    No es un fallo técnico: el turno debe terminar con un rechazo cortés, no con un 502. Azure
    filtra los intentos de manipulación (*jailbreak*) antes de llegar al modelo, así que la
    respuesta la tiene que poner el bot.
    """

    def __init__(self, message: str = "No puedo ayudarte con esa petición.") -> None:
        super().__init__("PETICION_RECHAZADA", message, 400)


def registrar_manejadores(app: FastAPI) -> None:
    """Registra los manejadores de error en la aplicación."""

    @app.exception_handler(ApiError)
    async def _manejar_error_api(_: Request, exc: Exception) -> JSONResponse:
        if not isinstance(exc, ApiError):  # pragma: no cover - salvaguarda de tipos
            raise exc
        return JSONResponse(status_code=exc.status_code, content=exc.como_documento())
