"""Registro de tools: descubrimiento, filtrado por capacidad, ejecución y auditoría (T3.1).

El orquestador (`agent/runtime.py`) y el LLM solo ven lo que este registro expone:

- `esquemas_openai()` → catálogo de funciones que se envía al modelo, **filtrado** por las
  capacidades habilitadas (`TOOLS_ENABLED` en `.env`): `data`, `memory`, `chart`, `export`…
- `ejecutar(nombre, ctx, argumentos)` → valida los argumentos con Pydantic, mide, audita y
  **nunca propaga una excepción** al bucle del agente: cualquier fallo se convierte en un
  `ToolResult` con `ok=False` y un código estable.

Todo lo que el registro hace vale para cualquier tool, presente o futura: por eso añadir una
tool de gráficos o de exportación en la Fase 9 no toca el runtime.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from importlib import import_module
from time import perf_counter
from typing import Any

import structlog
from pydantic import ValidationError

from app.config import Settings
from app.tools.base import (
    CODIGO_ARGUMENTOS_INVALIDOS,
    CODIGO_ERROR_INTERNO,
    CODIGO_NO_HABILITADA,
    CODIGO_TOOL_DESCONOCIDA,
    Tool,
    ToolContext,
    ToolResult,
    medir_ms,
)

_registro_log = structlog.get_logger("app.tools")

#: Módulos que se importan para que las tools se auto-registren.
MODULOS_DE_TOOLS: tuple[str, ...] = ("app.tools.data", "app.tools.memory", "app.tools.charts")

#: Longitud máxima de un valor de parámetro en la auditoría (evita volcar prompt injection).
_MAX_PARAMETRO = 200


@dataclass(slots=True)
class EntradaDeAuditoria:
    """Una ejecución de tool, tal como queda en `auditoria_tool` (T4.3 la persiste en PG)."""

    tool: str
    username: str
    ok: bool
    ms: int
    filas: int = 0
    error: str | None = None
    cod_form: int | None = None
    request_id: str | None = None
    conversacion_id: uuid.UUID | None = None
    parametros: dict[str, Any] = field(default_factory=dict)


#: Destino de la auditoría (inyectable: pruebas, PG en T4.3, logs por defecto).
Auditoria = Callable[[EntradaDeAuditoria], None]


def auditoria_compuesta(*destinos: Auditoria) -> Auditoria:
    """Encadena destinos de auditoría (p. ej. log estructurado **y** buffer para PostgreSQL).

    Si un destino falla, los siguientes se ejecutan igual: la auditoría no puede impedir que se
    registre el resto ni, mucho menos, romper la consulta del usuario.
    """

    def compuesta(entrada: EntradaDeAuditoria) -> None:
        for destino in destinos:
            try:
                destino(entrada)
            except Exception as exc:
                _registro_log.error(
                    "auditoria_fallida", tool=entrada.tool, error=type(exc).__name__
                )

    return compuesta


def buffer_de_auditoria() -> tuple[list[EntradaDeAuditoria], Auditoria]:
    """Destino de auditoría que, además de registrar en el log, acumula las entradas del turno.

    El registro de tools es **síncrono** y la sesión de PostgreSQL **asíncrona**, así que no puede
    escribir en la base desde la propia tool: se acumula aquí y el turno las persiste de una vez al
    terminar (`db/auditoria_repo.registrar`, T4.3/T4.4). Devuelve `(entradas, destino)`.
    """
    entradas: list[EntradaDeAuditoria] = []
    return entradas, auditoria_compuesta(auditoria_estructurada, entradas.append)


def _recortar(valor: Any) -> Any:
    """Recorta textos largos y convierte tipos no serializables para la auditoría."""
    if isinstance(valor, str):
        return valor if len(valor) <= _MAX_PARAMETRO else f"{valor[:_MAX_PARAMETRO]}…"
    if isinstance(valor, (int, float, bool)) or valor is None:
        return valor
    if isinstance(valor, Mapping):
        return {str(clave): _recortar(dato) for clave, dato in list(valor.items())[:20]}
    if isinstance(valor, Iterable) and not isinstance(valor, (bytes, bytearray)):
        return [_recortar(elemento) for elemento in list(valor)[:20]]
    return str(valor)[:_MAX_PARAMETRO]


def auditoria_estructurada(entrada: EntradaDeAuditoria) -> None:
    """Auditoría por defecto: una línea de log estructurada por ejecución."""
    eventos = asdict(entrada)
    if entrada.ok:
        _registro_log.info("tool", **eventos)
    else:
        _registro_log.warning("tool", **eventos)


class ToolRegistry:
    """Catálogo de tools disponible para el agente.

    `capacidades` es la lista blanca de grupos habilitados (`TOOLS_ENABLED`). Una tool cuyo
    `capability` no esté allí **no se ofrece al LLM ni se puede ejecutar** (doble barrera: el
    filtro del catálogo y la comprobación al ejecutar).
    """

    def __init__(
        self,
        *,
        capacidades: Sequence[str] = ("data",),
        auditoria: Auditoria | None = None,
    ) -> None:
        self.capacidades = tuple(capacidades)
        self.auditoria: Auditoria = auditoria or auditoria_estructurada
        self._tools: dict[str, Tool[Any]] = {}

    # ------------------------------------------------------------------ registro

    def registrar(self, tool: Tool[Any]) -> Tool[Any]:
        """Añade una tool. Valida el contrato y rechaza duplicados."""
        if not tool.name:
            raise ValueError(f"{type(tool).__name__}: falta `name`.")
        if not tool.description:
            raise ValueError(f"{tool.name}: falta `description` (es parte del prompt).")
        if not isinstance(getattr(tool, "args_model", None), type):
            raise ValueError(f"{tool.name}: falta `args_model`.")
        if tool.name in self._tools:
            raise ValueError(f"La tool '{tool.name}' ya está registrada.")
        self._tools[tool.name] = tool
        return tool

    def registrar_todas(self, tools: Iterable[Tool[Any]]) -> None:
        """Registra varias tools en orden."""
        for tool in tools:
            self.registrar(tool)

    def vaciar(self) -> None:
        """Elimina todas las tools (útil al recargar o en pruebas)."""
        self._tools.clear()

    def __contains__(self, nombre: object) -> bool:
        return nombre in self._tools

    def __len__(self) -> int:
        return len(self._tools)

    # ------------------------------------------------------------------ consulta

    def obtener(self, nombre: str) -> Tool[Any] | None:
        """Devuelve la tool por nombre, esté habilitada o no."""
        return self._tools.get(nombre)

    def nombres(self) -> list[str]:
        """Nombres de todas las tools registradas (sin filtrar)."""
        return sorted(self._tools)

    def todas(self) -> list[Tool[Any]]:
        """Todas las tools registradas, habilitadas o no, ordenadas por nombre."""
        return sorted(self._tools.values(), key=lambda t: t.name)

    def disponibles(self) -> list[Tool[Any]]:
        """Tools cuyo `capability` está habilitado, ordenadas por nombre."""
        return [t for t in self.todas() if self.habilitada(t)]

    def habilitada(self, tool: Tool[Any]) -> bool:
        """¿La capacidad de esta tool está habilitada en el entorno?"""
        return tool.capability in self.capacidades

    def esquemas_openai(self) -> list[dict[str, Any]]:
        """Catálogo de funciones para el LLM (solo las habilitadas)."""
        return [tool.esquema_openai() for tool in self.disponibles()]

    # ------------------------------------------------------------------ ejecución

    async def ejecutar(
        self,
        nombre: str,
        ctx: ToolContext,
        argumentos: Mapping[str, Any] | str | None = None,
    ) -> ToolResult:
        """Valida argumentos, ejecuta la tool, mide y audita. Nunca lanza excepciones."""
        inicio = perf_counter()
        tool = self.obtener(nombre)
        if tool is None:
            return self._auditar(
                self._entrada(ctx, nombre, inicio, error=CODIGO_TOOL_DESCONOCIDA),
                ToolResult.fallo(CODIGO_TOOL_DESCONOCIDA, f"No existe la herramienta '{nombre}'."),
            )

        if not self.habilitada(tool):
            return self._auditar(
                self._entrada(ctx, nombre, inicio, error=CODIGO_NO_HABILITADA),
                ToolResult.fallo(
                    CODIGO_NO_HABILITADA,
                    f"La herramienta '{nombre}' no está habilitada en este entorno.",
                ),
            )

        try:
            args = self._validar(tool, argumentos)
        except ValidationError as exc:
            problemas = [
                f"{'.'.join(str(p) for p in error['loc']) or 'argumentos'}: {error['msg']}"
                for error in exc.errors()[:5]
            ]
            return self._auditar(
                self._entrada(
                    ctx,
                    nombre,
                    inicio,
                    error=CODIGO_ARGUMENTOS_INVALIDOS,
                    parametros={"recibidos": _recortar(argumentos)},
                ),
                ToolResult.fallo(
                    CODIGO_ARGUMENTOS_INVALIDOS,
                    "Los argumentos no son válidos para esta herramienta.",
                    suggestions=problemas,
                ),
            )

        parametros = args.model_dump()
        try:
            resultado = await tool.run(ctx, args)
        except Exception as exc:  # el bucle del agente nunca debe caerse por una tool
            _registro_log.error(
                "tool_exception", tool=nombre, username=ctx.username, error=type(exc).__name__
            )
            resultado = ToolResult.fallo(
                CODIGO_ERROR_INTERNO,
                "La herramienta falló al obtener los datos. Inténtalo de nuevo o reformula.",
            )

        resultado.meta.setdefault("tool", nombre)
        resultado.meta["ms"] = medir_ms(inicio)
        if resultado.ok and resultado.data is not None:
            # Resultado disponible por referencia para las tools que lo consumen (Fase 9).
            resultado.result_ref = ctx.estado.guardar(resultado.data)

        return self._auditar(
            self._entrada(
                ctx,
                nombre,
                inicio,
                ok=resultado.ok,
                filas=int(resultado.meta.get("rows") or 0),
                error=resultado.error.code if resultado.error else None,
                parametros={clave: _recortar(valor) for clave, valor in parametros.items()},
            ),
            resultado,
        )

    # ------------------------------------------------------------------ interno

    def _entrada(
        self, ctx: ToolContext, nombre: str, inicio: float, **campos: Any
    ) -> EntradaDeAuditoria:
        """Entrada de auditoría con los datos que siempre vienen del contexto (nunca del LLM)."""
        base: dict[str, Any] = {
            "tool": nombre,
            "username": ctx.username,
            "ok": False,
            "ms": medir_ms(inicio),
            "request_id": ctx.request_id,
            "conversacion_id": ctx.conversacion_id,
            "cod_form": ctx.estado.cod_form,
        }
        base.update(campos)
        return EntradaDeAuditoria(**base)

    def _validar(self, tool: Tool[Any], argumentos: Mapping[str, Any] | str | None) -> Any:
        """Construye el modelo de argumentos a partir de JSON o de un diccionario."""
        if argumentos is None:
            return tool.args_model()
        if isinstance(argumentos, str):
            return tool.args_model.model_validate_json(argumentos)
        return tool.args_model.model_validate(dict(argumentos))

    def _auditar(self, entrada: EntradaDeAuditoria, resultado: ToolResult) -> ToolResult:
        """Envía la entrada a la auditoría y devuelve el resultado intacto."""
        try:
            self.auditoria(entrada)
        except Exception as exc:  # la auditoría nunca rompe una consulta
            _registro_log.error("auditoria_fallida", tool=entrada.tool, error=type(exc).__name__)
        return resultado


def construir_registro(
    settings: Settings,
    *,
    modulos: Sequence[str] | None = None,
    auditoria: Auditoria | None = None,
) -> ToolRegistry:
    """Importa los módulos de tools y devuelve el registro con las capacidades del entorno.

    No se cachea: el registro se construye al arrancar la aplicación (y en cada prueba), de modo
    que un cambio de `TOOLS_ENABLED` no exige reiniciar procesos intermedios.
    """
    for modulo in modulos if modulos is not None else MODULOS_DE_TOOLS:
        import_module(modulo)

    registro = ToolRegistry(capacidades=settings.tools_enabled, auditoria=auditoria)
    registro.registrar_todas(REGISTRO_POR_DEFECTO.todas())
    return registro


#: Registro en el que se auto-registran las tools al importar su módulo (`@herramienta`).
REGISTRO_POR_DEFECTO = ToolRegistry(capacidades=())


def herramienta(clase: type[Tool[Any]]) -> type[Tool[Any]]:
    """Decorador de auto-registro: `@herramienta class MiTool(Tool[...])`."""
    REGISTRO_POR_DEFECTO.registrar(clase())
    return clase


def limpiar_registro_por_defecto() -> None:
    """Vacía el registro global (solo para pruebas)."""
    REGISTRO_POR_DEFECTO.vaciar()
