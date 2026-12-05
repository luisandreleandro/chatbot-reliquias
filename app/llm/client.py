"""Cliente de Azure OpenAI para el agente (T3.3).

Envuelve `AsyncAzureOpenAI` para que el runtime no tenga que saber nada de la librería:

- Construye el cliente con la configuración del entorno (`AZURE_OPENAI_*`).
- **Reintenta** los fallos recuperables (429, timeout, error de conexión, 5xx) con espera
  exponencial; el resto falla al momento (un 401 no mejora reintentando).
- Traduce cualquier fallo a `ErrorDependencia` (502) con un mensaje que el usuario pueda leer:
  **no** se filtra el detalle del proveedor ni la clave.
- Devuelve una `RespuestaLLM` con lo que necesita el bucle del agente (contenido, llamadas a
  tools y consumo de tokens) en lugar del objeto crudo de la librería.

Los parámetros usados son los que se verificaron contra el deployment real (`scripts/check_llm.py`):
`max_completion_tokens` (nunca `max_tokens`) y `reasoning_effort="low"`. **`temperature` no se
envía** salvo que se configure: este deployment solo acepta su valor por defecto (D40).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, ClassVar

import structlog
from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncAzureOpenAI,
    BadRequestError,
    InternalServerError,
    RateLimitError,
)
from tenacity import (
    AsyncRetrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from app.config import Settings, get_settings
from app.core.errors import ErrorDependencia, PeticionRechazada

_registro = structlog.get_logger("app.llm")

#: Tokens de salida por defecto si el llamador no fija un tope.
MAX_TOKENS_POR_DEFECTO = 1200

#: Errores que merece la pena reintentar (los demás fallan al momento).
REINTENTABLES = (RateLimitError, APITimeoutError, APIConnectionError, InternalServerError)

#: Valor de `reasoning_effort` con el que el deployment admite function tools (ver D46).
SIN_RAZONAMIENTO = "none"

MENSAJE_NO_DISPONIBLE = (
    "El asistente no está disponible en este momento. Vuelve a intentarlo en unos segundos."
)

#: Respuesta cuando Azure bloquea la petición por política de contenido (intento de manipulación).
MENSAJE_RECHAZADO = (
    "No puedo ayudarte con esa petición. Pregúntame por los datos del formulario: un registro, un "
    "campo o un conteo."
)

#: Marcadores del rechazo por política de contenido en el 400 de Azure.
_MARCADORES_FILTRO = ("content_filter", "content management policy", "ResponsibleAIPolicyViolation")


def _es_filtro_de_contenido(exc: Exception) -> bool:
    """¿El 400 es un bloqueo por política de contenido (y no un parámetro mal enviado)?

    Se mira el **cuerpo** del error (estable: `code`/`innererror.code`) y, si el SDK no lo trae
    estructurado, el texto del error.
    """
    cuerpo = getattr(exc, "body", None)
    if isinstance(cuerpo, dict):
        error = cuerpo.get("error")
        if isinstance(error, dict):
            if error.get("code") == "content_filter":
                return True
            interno = error.get("innererror")
            if isinstance(interno, dict) and interno.get("code") == "ResponsibleAIPolicyViolation":
                return True

    detalle = str(exc)
    return any(marcador in detalle for marcador in _MARCADORES_FILTRO)


@dataclass(slots=True)
class LlamadaDeTool:
    """Una herramienta que el modelo ha pedido ejecutar."""

    id: str
    nombre: str
    #: Argumentos en JSON **tal cual** los envió el modelo (los valida el registro).
    argumentos: str


@dataclass(slots=True)
class RespuestaLLM:
    """Lo que el bucle del agente necesita de una respuesta del modelo."""

    contenido: str | None = None
    llamadas: list[LlamadaDeTool] = field(default_factory=list)
    finish_reason: str | None = None
    tokens_prompt: int = 0
    tokens_completitud: int = 0
    #: Mensaje original, para reinyectarlo en la conversación con sus `tool_calls`.
    mensaje: Any = None

    @property
    def pide_tools(self) -> bool:
        """¿El modelo quiere ejecutar herramientas?"""
        return bool(self.llamadas)


def _parsear(respuesta: Any) -> RespuestaLLM:
    """Convierte la respuesta del SDK en nuestra `RespuestaLLM`."""
    eleccion = respuesta.choices[0]
    mensaje = eleccion.message
    llamadas = [
        LlamadaDeTool(
            id=str(getattr(llamada, "id", "") or ""),
            nombre=str(getattr(llamada.function, "name", "") or ""),
            argumentos=str(getattr(llamada.function, "arguments", "") or "{}"),
        )
        for llamada in (getattr(mensaje, "tool_calls", None) or [])
    ]
    uso = getattr(respuesta, "usage", None)
    return RespuestaLLM(
        contenido=getattr(mensaje, "content", None),
        llamadas=llamadas,
        finish_reason=getattr(eleccion, "finish_reason", None),
        tokens_prompt=int(getattr(uso, "prompt_tokens", 0) or 0),
        tokens_completitud=int(getattr(uso, "completion_tokens", 0) or 0),
        mensaje=mensaje,
    )


class ClienteLLM:
    """Cliente de chat con herramientas contra Azure OpenAI."""

    #: Deployments que han pedido `reasoning_effort: none` para admitir function tools. Es una
    #: propiedad del **deployment**, no de la conexión, así que se comparte entre instancias del
    #: proceso: el golden set crea un cliente por prueba y no debe repetir el 400 en cada uno.
    _deployments_sin_razonamiento: ClassVar[set[str]] = set()

    def __init__(self, settings: Settings, *, cliente: Any | None = None) -> None:
        """`cliente` permite inyectar un doble en las pruebas (no se abre conexión)."""
        self.settings = settings
        self.deployment = settings.azure_openai_deployment_name
        self.reintentos = max(1, int(settings.llm_max_retries))
        self._cliente = cliente

    # ------------------------------------------------------------------ ciclo de vida

    @property
    def configurado(self) -> bool:
        """¿Hay endpoint, clave y deployment?"""
        return bool(
            self.settings.azure_openai_endpoint
            and self.settings.azure_openai_api_key.get_secret_value()
            and self.deployment
        )

    @property
    def cliente(self) -> Any:
        """Cliente del SDK, construido en el primer uso."""
        if self._cliente is None:
            if not self.configurado:
                raise ErrorDependencia(
                    "El asistente no está configurado (falta Azure OpenAI en el entorno)."
                )
            self._cliente = AsyncAzureOpenAI(
                azure_endpoint=self.settings.azure_openai_endpoint,
                api_key=self.settings.azure_openai_api_key.get_secret_value(),
                api_version=self.settings.azure_openai_api_version,
                timeout=float(self.settings.llm_timeout_seconds),
                # Los reintentos los controla `tenacity` para poder medirlos y registrarlos.
                max_retries=0,
            )
        return self._cliente

    async def cerrar(self) -> None:
        """Cierra el cliente (lifespan de la aplicación)."""
        if self._cliente is not None:
            cerrar = getattr(self._cliente, "close", None)
            if cerrar is not None:
                await cerrar()
            self._cliente = None

    # ------------------------------------------------------------------ llamada

    async def completar(
        self,
        mensajes: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | None = None,
        max_completion_tokens: int | None = None,
        temperature: float | None = None,
        reasoning_effort: str | None = None,
    ) -> RespuestaLLM:
        """Pide una respuesta al modelo, reintentando los fallos recuperables.

        Lanza `ErrorDependencia` (502) si se agotan los reintentos o si el fallo no es
        recuperable, con un mensaje apto para el usuario.
        """
        parametros: dict[str, Any] = {
            "model": self.deployment,
            "messages": mensajes,
            "max_completion_tokens": max_completion_tokens or MAX_TOKENS_POR_DEFECTO,
        }
        # La temperatura solo se envía si alguien la configura: el deployment responde 400 ante
        # cualquier valor distinto del suyo por defecto (D40).
        temperatura = temperature if temperature is not None else self.settings.llm_temperature
        if temperatura is not None:
            parametros["temperature"] = temperatura
        esfuerzo = reasoning_effort or self.settings.llm_reasoning_effort
        if esfuerzo:
            # Dejarlo vacío en el entorno permite usar deployments sin razonamiento (D8).
            parametros["reasoning_effort"] = (
                SIN_RAZONAMIENTO
                if self.deployment in self._deployments_sin_razonamiento
                else esfuerzo
            )
        if tools:
            parametros["tools"] = tools
            parametros["tool_choice"] = tool_choice or "auto"

        try:
            respuesta = await self._con_reintentos(parametros)
        except REINTENTABLES as exc:
            _registro.warning(
                "llm_no_disponible", error=type(exc).__name__, reintentos=self.reintentos
            )
            raise ErrorDependencia(MENSAJE_NO_DISPONIBLE) from exc
        except BadRequestError as exc:
            # El modelo no aceptó la petición. Hay tres casos distintos:
            # (a) filtro de contenido: Azure bloquea el prompt antes de llegar al modelo (los
            #     intentos de manipulación lo disparan, verificado) → es un rechazo, no un fallo;
            # (b) el deployment no admite `reasoning_effort` con function tools → se reintenta sin
            #     el parámetro y se recuerda (una sola vez por proceso);
            # (c) parámetros mal enviados: fallo de programación; el detalle va al log (nunca al
            #     usuario) porque es lo único que permite diagnosticarlo.
            detalle = str(exc)
            if _es_filtro_de_contenido(exc):
                _registro.warning("llm_prompt_bloqueado")
                raise PeticionRechazada(MENSAJE_RECHAZADO) from exc
            if "reasoning_effort" in parametros and "reasoning_effort" in detalle:
                # El modelo pide explícitamente `none`: omitir el parámetro no sirve, porque su
                # valor por defecto tampoco es compatible con las function tools.
                self._deployments_sin_razonamiento.add(self.deployment)
                parametros["reasoning_effort"] = SIN_RAZONAMIENTO
                _registro.warning(
                    "llm_reasoning_no_soportado",
                    deployment=self.deployment,
                    detalle=detalle[:200],
                )
                try:
                    respuesta = await self._con_reintentos(parametros)
                except REINTENTABLES as reintento:
                    raise ErrorDependencia(MENSAJE_NO_DISPONIBLE) from reintento
                except BadRequestError as reintento:
                    _registro.error(
                        "llm_peticion_invalida",
                        error=type(reintento).__name__,
                        detalle=str(reintento)[:400],
                    )
                    raise ErrorDependencia(
                        "El asistente no pudo procesar la consulta. Avisa al equipo técnico."
                    ) from reintento
                return _parsear(respuesta)
            _registro.error(
                "llm_peticion_invalida", error=type(exc).__name__, detalle=detalle[:400]
            )
            raise ErrorDependencia(
                "El asistente no pudo procesar la consulta. Avisa al equipo técnico."
            ) from exc
        except APIStatusError as exc:
            _registro.error("llm_error_api", status=getattr(exc, "status_code", None))
            raise ErrorDependencia(MENSAJE_NO_DISPONIBLE) from exc

        return _parsear(respuesta)

    async def _con_reintentos(self, parametros: dict[str, Any]) -> Any:
        """Ejecuta la llamada con reintentos y espera exponencial.

        Solo se reintentan los fallos recuperables: un error de credenciales o de parámetros no
        mejora repitiéndolo.
        """
        reintentador = AsyncRetrying(
            stop=stop_after_attempt(self.reintentos),
            wait=wait_exponential(multiplier=0.5, max=8),
            retry=retry_if_exception_type(REINTENTABLES),
            reraise=True,
        )
        async for intento in reintentador:
            with intento:
                return await self.cliente.chat.completions.create(**parametros)
        raise ErrorDependencia(MENSAJE_NO_DISPONIBLE)  # pragma: no cover - inalcanzable


def construir_cliente(settings: Settings) -> ClienteLLM:
    """Crea el cliente del agente (se inyecta en la aplicación y en el runtime)."""
    return ClienteLLM(settings)


_cliente_del_proceso: ClienteLLM | None = None


def get_cliente(settings: Settings | None = None) -> ClienteLLM:
    """Cliente compartido del proceso, construido en el primer uso (T4.4).

    Se comparte a propósito: el cliente guarda el *pool* de conexiones a Azure y crear uno por
    petición tiraría la conexión (y el TLS) de cada turno. Se construye de forma perezosa para que
    importar la aplicación no abra nada ni exija credenciales.
    """
    global _cliente_del_proceso
    if _cliente_del_proceso is None:
        _cliente_del_proceso = ClienteLLM(settings or get_settings())
    return _cliente_del_proceso


async def cerrar_cliente() -> None:
    """Cierra el cliente compartido (lifespan de la aplicación y pruebas)."""
    global _cliente_del_proceso
    if _cliente_del_proceso is not None:
        await _cliente_del_proceso.cerrar()
    _cliente_del_proceso = None
