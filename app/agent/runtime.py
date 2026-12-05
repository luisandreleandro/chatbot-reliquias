"""Bucle del agente (T3.4, `docs/02_DISENO.md §1.1`).

Un turno es un bucle *ReAct* con *function calling*:

1. Se arma el contexto (prompt del sistema + estado de trabajo + historial + mensaje).
2. Se llama al modelo con el catálogo de tools **filtrado por capacidad**.
3. Si el modelo pide herramientas, se ejecutan (en paralelo, porque son independientes entre sí)
   y sus resultados vuelven como observaciones.
4. Se repite hasta que el modelo responde con texto o se agota `MAX_TOOL_ITERATIONS`.

Garantías de este módulo:

- **El alcance no lo decide el modelo**: el formulario se valida contra los habilitados del
  usuario (`exigir_acceso`) antes de llamar al modelo, y cada tool vuelve a validarlo.
- **El bucle no se cae**: el registro de tools nunca lanza (convierte los fallos en
  observaciones), así que el modelo puede reaccionar a un error en lugar de romper el turno.
- **Nada de bucles infinitos**: como máximo `MAX_TOOL_ITERATIONS` vueltas; si se agota, se
  responde con lo último que sí funcionó y se marca `detuvo_por_limite`.

La persistencia (PostgreSQL), la memoria de largo plazo y la auditoría llegan en la Fase 4: este
módulo devuelve la conversación completa del turno para que quien llame decida qué guardar.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

import structlog

from app.agent.context import (
    bloque_de_estado,
    construir_mensajes,
    recortar_historial,
    ultimo_correlativo,
)
from app.agent.prompts import prompt_de_sistema
from app.config import Settings
from app.core.errors import PeticionRechazada
from app.llm.client import LlamadaDeTool, RespuestaLLM
from app.tools.base import Artefacto, ToolContext, ToolResult
from app.tools.charts.graficos import es_objeto_de_grafico, grafico_del_resultado
from app.tools.registry import ToolRegistry

_registro = structlog.get_logger("app.agent")

#: Respuesta cuando se agotan las iteraciones sin que el modelo concluya.
MENSAJE_LIMITE = (
    "No he podido completar la consulta con los datos disponibles. Prueba a concretar más la "
    "pregunta o a acotarla a un registro concreto."
)
#: Respuesta cuando el modelo termina sin texto y sin nada útil que devolver.
MENSAJE_SIN_RESPUESTA = (
    "No he encontrado datos que respondan a esa pregunta. ¿Quieres que la reformulemos?"
)
#: Prefijo del texto de reserva: deja claro que la consulta no llegó a cerrarse.
PREFIJO_RESERVA = "No he podido cerrar la consulta; esto es lo que obtuve: "

#: Tool de catálogo que el agente tiende a repetir en vez de consultar datos.
BUSCAR_CAMPO = "buscar_campo"
#: Tope de búsquedas de campo **por turno** (cada una cuesta una ida y vuelta al LLM y al catálogo).
MAX_BUSQUEDAS_DE_CAMPO = 3
#: Código del aviso que recibe el modelo cuando gasta sus búsquedas.
CODIGO_BUSQUEDA_LIMITADA = "BUSQUEDA_LIMITADA"


def _aviso_de_busqueda_agotada() -> dict[str, Any]:
    """Observación que empuja al modelo a usar los campos que ya resolvió."""
    return ToolResult.fallo(
        CODIGO_BUSQUEDA_LIMITADA,
        f"Ya has buscado campos {MAX_BUSQUEDAS_DE_CAMPO} veces en este turno. No busques más: "
        "usa el `nombre_campo` que ya recibiste en la herramienta de datos "
        "(`obtener_valor_campo`, `contar_registros`, `contar_checklist`, "
        "`agregar_campo_numerico`, `extremo_campo_numerico`) o responde con lo que tengas.",
    ).como_documento()


class ClienteDeChat(Protocol):
    """Lo que el runtime necesita de un cliente del LLM (permite dobles en las pruebas)."""

    async def completar(
        self,
        mensajes: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = ...,
        tool_choice: str | None = ...,
        max_completion_tokens: int | None = ...,
    ) -> RespuestaLLM: ...


@dataclass(slots=True)
class ToolEjecutada:
    """Registro de una herramienta ejecutada durante el turno (para la auditoría y la respuesta)."""

    nombre: str
    ok: bool
    error: str | None = None
    ms: int = 0
    referencia: str | None = None


class ObservadorDeTurno(Protocol):
    """Sigue el turno desde fuera para poder contarlo en directo (SSE, T4.4).

    Los métodos son **opcionales**: si el observador no implementa alguno, se ignora. Cualquier
    fallo del observador se traga: contar el turno no puede romper el turno.
    """

    async def tool_start(self, nombre: str) -> None: ...

    async def tool_end(self, ejecutada: ToolEjecutada) -> None: ...

    async def artefacto(self, artefacto: Artefacto) -> None: ...

    async def grafico(self, grafico: dict[str, Any]) -> None: ...


@dataclass(slots=True)
class ResultadoTurno:
    """Todo lo que produce un turno."""

    respuesta: str
    tool_calls: list[ToolEjecutada] = field(default_factory=list)
    artifacts: list[Artefacto] = field(default_factory=list)
    #: Gráficos del turno, ya en el objeto que dibuja el cliente (`{tipo, titulo, series}`, T9.18).
    graficos: list[dict[str, Any]] = field(default_factory=list)
    #: Cuántos de esos gráficos los añadió el turno solo (nadie los pidió). Si el usuario pide uno,
    #: el suyo manda y los automáticos del turno se descartan: dos gráficos del mismo dato sobran.
    automaticos: int = 0
    iteraciones: int = 0
    tokens_prompt: int = 0
    tokens_completitud: int = 0
    detuvo_por_limite: bool = False
    #: Conversación completa del turno (incluye el prompt del sistema y las observaciones).
    mensajes: list[dict[str, Any]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """¿El turno terminó con una respuesta útil (no por límite)?"""
        return not self.detuvo_por_limite


class AgenteRuntime:
    """Ejecuta un turno del agente: razona, usa herramientas y responde."""

    def __init__(
        self,
        settings: Settings,
        *,
        cliente: ClienteDeChat,
        registro: ToolRegistry,
    ) -> None:
        self.settings = settings
        self.cliente = cliente
        self.registro = registro

    async def responder(
        self,
        mensaje: str,
        ctx: ToolContext,
        *,
        cod_form: int,
        historial: Sequence[dict[str, Any]] | None = None,
        memoria: str | None = None,
        contexto: str | None = None,
        observador: ObservadorDeTurno | None = None,
    ) -> ResultadoTurno:
        """Ejecuta el turno completo y devuelve la respuesta y su rastro.

        Lanza `FormularioNoHabilitado` (403) si el formulario no es del usuario: la comprobación
        ocurre **antes** de gastar una llamada al modelo.
        """
        formulario = ctx.user_context.exigir_acceso(cod_form)
        ctx.estado.cod_form = formulario.cod_form
        if ctx.estado.correlativo is None and historial:
            ctx.estado.correlativo = ultimo_correlativo(historial)

        sistema = prompt_de_sistema(formulario, memoria=memoria, contexto=contexto)
        estado_texto = bloque_de_estado(formulario, ctx.estado)
        if estado_texto:
            sistema = f"{sistema}\n\n{estado_texto}"

        mensajes = construir_mensajes(
            sistema=sistema,
            mensaje=mensaje,
            historial=recortar_historial(historial or [], turnos=int(self.settings.history_turns)),
        )
        esquemas = self.registro.esquemas_openai()
        return await self._bucle(mensajes, ctx, esquemas, observador)

    # ------------------------------------------------------------------ interno

    async def _bucle(
        self,
        mensajes: list[dict[str, Any]],
        ctx: ToolContext,
        esquemas: list[dict[str, Any]],
        observador: ObservadorDeTurno | None = None,
    ) -> ResultadoTurno:
        """Bucle razonamiento → herramientas → observaciones hasta la respuesta final."""
        limite = max(1, int(self.settings.max_tool_iterations))
        resultado = ResultadoTurno(respuesta="", mensajes=mensajes)
        ultimos_textos: list[str] = []
        busquedas = 0

        for iteracion in range(1, limite + 1):
            try:
                respuesta = await self._pedir(mensajes, esquemas)
            except PeticionRechazada as exc:
                # Azure bloquea el prompt antes de llegar al modelo (intentos de manipulación).
                # No es un fallo: el turno termina con un rechazo cortés escrito por el bot.
                _registro.warning(
                    "turno_rechazado_por_politica",
                    username=ctx.username,
                    request_id=ctx.request_id,
                )
                resultado.respuesta = exc.message
                resultado.mensajes = mensajes
                return resultado
            resultado.iteraciones = iteracion
            resultado.tokens_prompt += respuesta.tokens_prompt
            resultado.tokens_completitud += respuesta.tokens_completitud

            if not respuesta.pide_tools:
                resultado.respuesta = self._formatear(respuesta.contenido or "", ultimos_textos)
                resultado.mensajes = mensajes
                return resultado

            mensajes.append(_mensaje_del_modelo(respuesta))
            bloqueadas: dict[str, dict[str, Any]] = {}
            for llamada in respuesta.llamadas:
                if llamada.nombre != BUSCAR_CAMPO:
                    continue
                if busquedas >= MAX_BUSQUEDAS_DE_CAMPO:
                    bloqueadas[llamada.id] = _aviso_de_busqueda_agotada()
                else:
                    busquedas += 1
            observaciones, textos = await self._ejecutar(
                respuesta.llamadas,
                ctx,
                resultado,
                bloqueadas=bloqueadas,
                observador=observador,
            )
            mensajes.extend(observaciones)
            ultimos_textos.extend(textos)

            _registro.info(
                "turno_iteracion",
                iteracion=iteracion,
                tools=[llamada.nombre for llamada in respuesta.llamadas],
                username=ctx.username,
                request_id=ctx.request_id,
            )

        resultado.detuvo_por_limite = True
        # Si alguna tool devolvió texto útil se aprovecha; si ninguna lo hizo (por ejemplo porque
        # todas fallaron), el mensaje correcto es el de límite: no es que «no haya datos».
        resultado.respuesta = (
            self._formatear("", ultimos_textos) if ultimos_textos else MENSAJE_LIMITE
        )
        resultado.mensajes = mensajes
        _registro.warning(
            "turno_sin_concluir",
            iteraciones=limite,
            username=ctx.username,
            request_id=ctx.request_id,
        )
        return resultado

    async def _pedir(
        self, mensajes: list[dict[str, Any]], esquemas: list[dict[str, Any]]
    ) -> RespuestaLLM:
        """Llama al modelo con el catálogo de tools disponible."""
        return await self.cliente.completar(mensajes, tools=esquemas or None)

    async def _ejecutar(
        self,
        llamadas: Sequence[LlamadaDeTool],
        ctx: ToolContext,
        resultado: ResultadoTurno,
        *,
        bloqueadas: Mapping[str, dict[str, Any]] | None = None,
        observador: ObservadorDeTurno | None = None,
    ) -> tuple[list[dict[str, Any]], list[str]]:
        """Ejecuta las herramientas pedidas **en paralelo** y devuelve observaciones y textos.

        Son independientes entre sí (cada una valida sus argumentos y consulta por su cuenta), así
        que ejecutarlas a la vez reduce la latencia del turno: con la BD remota, cada viaje ronda
        los 400 ms (D9). `bloqueadas` permite contestar a una llamada **sin ejecutarla** (guarda de
        búsquedas): se mantiene su `tool_call_id` para que el modelo reciba la respuesta.
        """
        sin_ejecutar = bloqueadas or {}
        a_ejecutar = [llamada for llamada in llamadas if llamada.id not in sin_ejecutar]
        for llamada in a_ejecutar:
            await _avisar(observador, "tool_start", llamada.nombre)
        ejecuciones = await asyncio.gather(
            *(
                self.registro.ejecutar(llamada.nombre, ctx, llamada.argumentos)
                for llamada in a_ejecutar
            )
        )
        por_llamada = {
            llamada.id: ejecucion
            for llamada, ejecucion in zip(a_ejecutar, ejecuciones, strict=True)
        }

        observaciones: list[dict[str, Any]] = []
        textos: list[str] = []
        for llamada in llamadas:
            documento = sin_ejecutar.get(llamada.id)
            if documento is not None:
                resultado.tool_calls.append(
                    ToolEjecutada(nombre=llamada.nombre, ok=False, error=CODIGO_BUSQUEDA_LIMITADA)
                )
                observaciones.append(_observacion(llamada, documento))
                continue

            tool_result = por_llamada[llamada.id]
            ejecutada = ToolEjecutada(
                nombre=llamada.nombre,
                ok=tool_result.ok,
                error=tool_result.error.code if tool_result.error else None,
                ms=int(tool_result.meta.get("ms") or 0),
                referencia=tool_result.result_ref,
            )
            resultado.tool_calls.append(ejecutada)
            await _avisar(observador, "tool_end", ejecutada)
            if tool_result.artifacts:
                resultado.artifacts.extend(tool_result.artifacts)
                for artefacto in tool_result.artifacts:
                    await _avisar(observador, "artefacto", artefacto)
            # El gráfico **no lo pide el modelo**: se dibuja cuando el resultado se presta (T9.18).
            # `grafico_del_resultado` devuelve el que la tool ya trae hecho (petición explícita) o
            # el automático de un reparto; a lo sumo **uno** automático por turno, porque dos
            # conteos del mismo turno pintarían dos veces lo mismo. Y si el usuario pide uno, el
            # suyo sustituye al automático (serían el mismo dato dibujado dos veces).
            if tool_result.ok:
                grafico = grafico_del_resultado(tool_result.data)
                if grafico is not None:
                    if es_objeto_de_grafico(tool_result.data):
                        del resultado.graficos[: resultado.automaticos]
                        resultado.automaticos = 0
                    elif resultado.graficos:
                        grafico = None
                if grafico is not None:
                    resultado.graficos.append(grafico)
                    if not es_objeto_de_grafico(tool_result.data):
                        resultado.automaticos += 1
                    await _avisar(observador, "grafico", grafico)
            if tool_result.texto:
                # Se guarda para poder responder algo útil si se agotan las iteraciones.
                textos.append(tool_result.texto)
            observaciones.append(_observacion(llamada, tool_result.como_documento()))
        return observaciones, textos

    def _formatear(self, contenido: str, ultimos_textos: Sequence[str]) -> str:
        """Texto final: el del modelo o, si vino vacío, lo último que sí devolvieron las tools.

        Cuando se recurre a la reserva se dice: presentar datos sueltos como si fueran la respuesta
        dejaría al usuario sin saber que la consulta no llegó a cerrarse.
        """
        limpio = contenido.strip()
        if limpio:
            return limpio
        if ultimos_textos:
            return PREFIJO_RESERVA + "; ".join(dict.fromkeys(ultimos_textos))
        return MENSAJE_SIN_RESPUESTA


def _observacion(llamada: LlamadaDeTool, documento: dict[str, Any]) -> dict[str, Any]:
    """Mensaje `role: tool` con el resultado (o el aviso) de una llamada del modelo."""
    return {
        "role": "tool",
        "tool_call_id": llamada.id,
        "content": json.dumps(documento, ensure_ascii=False),
    }


async def _avisar(observador: ObservadorDeTurno | None, evento: str, dato: Any) -> None:
    """Avisa al observador del turno (SSE). Si algo falla, el turno sigue igual.

    Contar en directo lo que va pasando es un extra para el usuario: un cliente que se ha ido, una
    cola llena o un observador mal escrito no pueden impedir que la consulta termine.
    """
    if observador is None:
        return
    metodo = getattr(observador, evento, None)
    if metodo is None:
        return
    try:
        await metodo(dato)
    except Exception as exc:
        _registro.warning("observador_fallido", evento=evento, error=type(exc).__name__)


def _mensaje_del_modelo(respuesta: RespuestaLLM) -> dict[str, Any]:
    """Reconstruye el mensaje del asistente con sus `tool_calls` para reinyectarlo.

    Se construye el diccionario a mano (en lugar de reenviar el objeto del SDK) para que el bucle
    no dependa de la librería del proveedor y las pruebas puedan inspeccionarlo.
    """
    return {
        "role": "assistant",
        "content": respuesta.contenido or "",
        "tool_calls": [
            {
                "id": llamada.id,
                "type": "function",
                "function": {"name": llamada.nombre, "arguments": llamada.argumentos},
            }
            for llamada in respuesta.llamadas
        ],
    }
