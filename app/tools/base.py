"""Contrato de las tools del agente (T3.1, `docs/02_DISENO.md §4`).

Una tool es una clase que declara:

- `name` y `description` → lo que ve el LLM (la descripción es parte del prompt: explica
  *cuándo* usarla, no solo qué hace).
- `args_model` → un modelo Pydantic con `extra="forbid"`; de ahí sale el JSON Schema estricto.
- `capability` → grupo funcional (`data`, `memory`, `chart`, …) que permite habilitarlas o
  deshabilitarlas por entorno (`TOOLS_ENABLED`).
- `read_only` → las de datos **solo leen**; el registro lo deja auditado.
- `run(ctx, args)` → el trabajo real. **El `UserContext` va en `ctx`, nunca en los argumentos
  del LLM**: el usuario no es un parámetro que el modelo pueda elegir.

Reglas no negociables (heredadas de `AGENTS.md` y `docs/04_SEGURIDAD.md`):

1. El LLM **nunca** escribe SQL: las tools usan SQL fijo y parametrizado.
2. Los datos se leen **solo** con `UFN_FORMITEM`/`UFN_FORMITEM_DETALLE` y `ctx.username`.
3. Nada de valores de registros en las respuestas sin pasar por `catalog/datatypes.py`
   (`texto` ya formateado), para que el LLM no reformatee cifras.
4. Si una tool falla, devuelve un `ToolResult` con `ok=False` y un código estable; **no**
   propaga la excepción al LLM ni expone detalles internos.
"""

from __future__ import annotations

import time
import uuid
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar, Generic, TypeVar

if TYPE_CHECKING:
    from app.memory.long_term import MemoriaDeUsuario

from pydantic import BaseModel, ConfigDict
from sqlalchemy import Engine

from app.config import Settings
from app.security.gate import UserContext

# --------------------------------------------------------------------------- argumentos

ArgsT = TypeVar("ArgsT", bound="ArgumentosDeTool")


class ArgumentosDeTool(BaseModel):
    """Base de los argumentos de una tool.

    `extra="forbid"` produce `additionalProperties: false` en el JSON Schema, que es lo que
    exige `docs/04_SEGURIDAD.md §5`: si el modelo se inventa un parámetro, la validación falla
    en vez de ignorarse en silencio.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# --------------------------------------------------------------------------- resultados

# Códigos de error estables: el LLM los interpreta y las pruebas los verifican.
CODIGO_ARGUMENTOS_INVALIDOS = "ARGUMENTOS_INVALIDOS"
CODIGO_TOOL_DESCONOCIDA = "TOOL_DESCONOCIDA"
CODIGO_NO_HABILITADA = "TOOL_NO_HABILITADA"
CODIGO_ERROR_INTERNO = "ERROR_INTERNO"


@dataclass(slots=True)
class Artefacto:
    """Artefacto producido por una tool (gráfico, CSV…). La Fase 9 los materializa."""

    kind: str
    mime: str
    titulo: str = ""
    id: str | None = None
    url: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ErrorDeTool:
    """Error legible por el LLM, con sugerencias cuando las hay."""

    code: str
    message: str
    suggestions: list[str] = field(default_factory=list)


@dataclass(slots=True)
class ToolResult:
    """Resultado de una tool: JSON `{ok, data, error?, meta, artifacts?}`.

    `result_ref` es la referencia con la que el resultado queda guardado en el estado del turno
    (lo asigna el registro). Las tools futuras de gráficos/exportación reciben esa referencia en
    lugar de las cifras, para que el LLM no las reescriba (`docs/02_DISENO.md §4`).
    """

    ok: bool
    data: Any = None
    error: ErrorDeTool | None = None
    meta: dict[str, Any] = field(default_factory=dict)
    artifacts: list[Artefacto] = field(default_factory=list)
    result_ref: str | None = None
    # Texto ya formateado (es-PE) para que el LLM no reformatee cifras.
    texto: str | None = None

    @classmethod
    def exito(
        cls,
        data: Any = None,
        *,
        texto: str | None = None,
        filas: int | None = None,
        artifacts: list[Artefacto] | None = None,
        meta: Mapping[str, Any] | None = None,
    ) -> ToolResult:
        """Resultado correcto."""
        metadatos = dict(meta or {})
        if filas is not None:
            metadatos["rows"] = filas
        return cls(ok=True, data=data, meta=metadatos, artifacts=list(artifacts or []), texto=texto)

    @classmethod
    def fallo(
        cls,
        code: str,
        message: str,
        *,
        suggestions: list[str] | None = None,
        filas: int = 0,
    ) -> ToolResult:
        """Resultado con error controlado (`ok=False`)."""
        return cls(
            ok=False,
            error=ErrorDeTool(code=code, message=message, suggestions=list(suggestions or [])),
            meta={"rows": filas},
        )

    def como_documento(self) -> dict[str, Any]:
        """Representación JSON que se le devuelve al LLM (sin claves vacías)."""
        documento: dict[str, Any] = {"ok": self.ok, "data": self.data, "meta": dict(self.meta)}
        if self.texto:
            documento["texto"] = self.texto
        if self.error is not None:
            error: dict[str, Any] = {"code": self.error.code, "message": self.error.message}
            if self.error.suggestions:
                error["suggestions"] = list(self.error.suggestions)
            documento["error"] = error
        if self.artifacts:
            documento["artifacts"] = [
                {"id": a.id, "kind": a.kind, "mime": a.mime, "titulo": a.titulo, "url": a.url}
                for a in self.artifacts
            ]
        if self.result_ref:
            documento["result_ref"] = self.result_ref
        return documento


# --------------------------------------------------------------------------- contexto


@dataclass(slots=True)
class EstadoDeTurno:
    """Datos de trabajo del turno que las tools comparten.

    Sirve para resolver elipsis conversacionales («¿y en MEDIO AMBIENTE?» usa el mismo
    `correlativo`) y para pasar resultados **por referencia** a las tools de gráficos/exportación.
    Se persiste con la sesión en la Fase 4; aquí vive en memoria del turno.
    """

    cod_form: int | None = None
    correlativo: str | None = None
    resultados: dict[str, Any] = field(default_factory=dict)

    def guardar(self, datos: Any) -> str:
        """Guarda un resultado y devuelve su referencia (`r1`, `r2`, …)."""
        referencia = f"r{len(self.resultados) + 1}"
        self.resultados[referencia] = datos
        return referencia

    def obtener(self, referencia: str) -> Any | None:
        """Recupera un resultado previamente guardado."""
        return self.resultados.get(referencia)


@dataclass(slots=True)
class ToolContext:
    """Todo lo que una tool necesita, sin que el LLM pueda tocarlo.

    `username` y `user_context` salen del JWT validado; **no** se pasan por argumentos.
    """

    username: str
    user_context: UserContext
    settings: Settings
    engine: Engine | None = None
    estado: EstadoDeTurno = field(default_factory=EstadoDeTurno)
    es_aprobador: bool = False
    request_id: str | None = None
    #: Conversación a la que pertenece el turno (para la auditoría, T4.3).
    conversacion_id: uuid.UUID | None = None
    #: Memoria de largo plazo del usuario (la construye la API; `None` si no está disponible).
    memoria: MemoriaDeUsuario | None = None
    #: Cliente de embeddings y cliente de Qdrant (Fase 6): los usa el **catálogo semántico** para
    #: resolver campos por significado. Sin ellos, `buscar_campo` sigue resolviendo con la búsqueda
    #: difusa, así que son opcionales a propósito (las pruebas de tools no los necesitan).
    embeddings: Any | None = None
    vector: Any | None = None
    #: Almacén de artefactos del usuario (`app/artifacts/store.py`, Fase 9). Lo usan las tools que
    #: **producen archivos** (gráficos, exportaciones) para guardarlos y devolver un artefacto con
    #: `id` y `url`: la tool no maneja rutas ni sesiones, solo pide guardar unos bytes. Es `None`
    #: en los contextos donde no hay artefactos (pruebas unitarias, scripts de diagnóstico).
    almacen: Any | None = None

    def puede_usar(self, cod_form: int) -> bool:
        """¿El usuario tiene ese formulario habilitado para el bot?"""
        return self.user_context.puede_consultar(cod_form)


# --------------------------------------------------------------------------- la tool


class Tool(ABC, Generic[ArgsT]):
    """Base de todas las tools. Ver el docstring del módulo para el contrato."""

    name: ClassVar[str] = ""
    description: ClassVar[str] = ""
    args_model: ClassVar[type[ArgumentosDeTool]]
    capability: ClassVar[str] = "data"
    #: Las tools de datos son de solo lectura; el registro lo verifica en las pruebas.
    read_only: ClassVar[bool] = True
    #: `False` para tools que no tocan SQL Server (memoria, gráficos…).
    requires_engine: ClassVar[bool] = True

    @abstractmethod
    async def run(self, ctx: ToolContext, args: ArgsT) -> ToolResult:
        """Ejecuta la tool. Nunca lanza excepciones: devuelve `ToolResult.fallo(...)`."""

    def esquema_openai(self) -> dict[str, Any]:
        """Esquema de function-calling para Azure OpenAI."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.args_model.model_json_schema(),
            },
        }


def medir_ms(inicio: float) -> int:
    """Milisegundos transcurridos desde `inicio` (para `meta.ms`)."""
    return round((time.perf_counter() - inicio) * 1000)
