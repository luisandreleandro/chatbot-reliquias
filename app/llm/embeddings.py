"""Embeddings para la memoria de largo plazo (T4.2b).

Los embeddings van a **OpenAI directo** (`OPENAI_API_KEY`), no al recurso de Azure que usa el
chat: son dos servicios distintos (D4) y así el modelo del chat se puede cambiar sin arrastrar la
dimensión de los vectores existentes.

Regla que no se puede saltar: el tamaño del vector tiene que coincidir con el de la colección de
Qdrant. Si no coincide, se falla con un mensaje claro en lugar de guardar puntos que luego no se
podrán consultar.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import structlog
from openai import AsyncOpenAI

from app.config import Settings, get_settings
from app.core.errors import ErrorDependencia

_registro = structlog.get_logger("app.llm.embeddings")

MENSAJE_NO_CONFIGURADO = "Los embeddings no están configurados (falta OPENAI_API_KEY)."
MENSAJE_FALLO = "No se pudo calcular el embedding del texto."


class ClienteDeEmbeddings:
    """Cliente de embeddings con el SDK de OpenAI."""

    def __init__(self, settings: Settings | None = None, *, cliente: Any | None = None) -> None:
        """`cliente` permite inyectar un doble en las pruebas (no se abre conexión)."""
        self.settings = settings or get_settings()
        self.modelo = self.settings.embeddings_model_name
        self.dimension = int(self.settings.embeddings_vector_size)
        self._cliente = cliente

    @property
    def configurado(self) -> bool:
        """¿Hay clave de OpenAI?"""
        return bool(
            self.settings.openai_api_key and self.settings.openai_api_key.get_secret_value()
        )

    @property
    def cliente(self) -> Any:
        """Cliente del SDK, construido en el primer uso."""
        if self._cliente is None:
            if not self.configurado:
                raise ErrorDependencia(MENSAJE_NO_CONFIGURADO)
            self._cliente = AsyncOpenAI(
                api_key=self.settings.openai_api_key.get_secret_value(),  # type: ignore[union-attr]
                timeout=float(self.settings.llm_timeout_seconds),
                max_retries=1,
            )
        return self._cliente

    async def cerrar(self) -> None:
        """Cierra el cliente (lifespan de la aplicación)."""
        if self._cliente is not None:
            cerrar = getattr(self._cliente, "close", None)
            if cerrar is not None:
                await cerrar()
            self._cliente = None

    async def embeber(self, textos: Sequence[str]) -> list[list[float]]:
        """Vector de cada texto, en el mismo orden.

        Lanza `ErrorDependencia` si no hay configuración o si el servicio falla: quien llama decide
        si puede seguir sin memoria (D14).
        """
        if not textos:
            return []
        if not self.configurado:
            raise ErrorDependencia(MENSAJE_NO_CONFIGURADO)

        try:
            respuesta = await self.cliente.embeddings.create(model=self.modelo, input=list(textos))
        except Exception as exc:
            _registro.warning("embeddings_fallidos", error=type(exc).__name__)
            raise ErrorDependencia(MENSAJE_FALLO) from exc

        vectores = [list(dato.embedding) for dato in respuesta.data]
        for vector in vectores:
            if len(vector) != self.dimension:
                raise ErrorDependencia(
                    f"El modelo {self.modelo} devolvió {len(vector)} dimensiones y la colección "
                    f"espera {self.dimension} (revisa EMBEDDINGS_VECTOR_SIZE)."
                )
        return vectores

    async def embeber_uno(self, texto: str) -> list[float] | None:
        """Vector de un texto, o `None` si no se puede calcular.

        Es la variante tolerante que usa la memoria: quedarse sin memoria de largo plazo degrada
        el contexto, pero no puede tumbar el turno del usuario.
        """
        if not self.configurado:
            return None
        try:
            vectores = await self.embeber([texto])
        except ErrorDependencia as exc:
            _registro.warning("embedding_descartado", detalle=str(exc)[:120])
            return None
        return vectores[0] if vectores else None


_cliente_del_proceso: ClienteDeEmbeddings | None = None


def get_cliente(settings: Settings | None = None) -> ClienteDeEmbeddings:
    """Cliente de embeddings compartido por el proceso.

    Se comparte por el mismo motivo que el del modelo: el SDK guarda su *pool* de conexiones y
    crear uno por petición tiraría el TLS de cada turno. Lo usan la memoria de largo plazo y el
    catálogo semántico de campos (Fase 6), que son dos consumidores del **mismo** servicio.
    """
    global _cliente_del_proceso
    if _cliente_del_proceso is None:
        _cliente_del_proceso = ClienteDeEmbeddings(settings)
    return _cliente_del_proceso


async def cerrar_cliente() -> None:
    """Cierra el cliente compartido (lifespan de la aplicación y pruebas)."""
    global _cliente_del_proceso
    if _cliente_del_proceso is not None:
        await _cliente_del_proceso.cerrar()
    _cliente_del_proceso = None
