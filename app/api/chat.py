"""`POST /v1/chat`: el turno completo del agente por HTTP (T4.4).

Un turno, de principio a fin:

1. se comprueba que el formulario pedido es del usuario (**antes** de gastar tokens);
2. se prepara la conversación (ventana de historial, resumen rodante, estado de trabajo) y se
   recupera la memoria de largo plazo relevante;
3. se guarda la pregunta y se ejecuta el runtime del agente (que solo consulta vía tools);
4. se guardan la respuesta, el estado y la **auditoría** de las tools usadas;
5. se devuelve `{conversation_id, answer, tool_calls, artifacts, charts, usage, request_id}`.

Con `stream=true` se devuelve lo mismo por SSE (`token|tool_start|tool_end|artifact|done`) para que
el cliente pueda ir pintando la respuesta. **Nota honesta sobre el streaming (D52):** el deployment
no permite *streaming* mientras usa function calling, así que los eventos de tools salen en directo
y el texto final se emite troceado cuando el turno concluye; el contrato de eventos no cambia
cuando el proveedor permita emitir tokens de verdad.

El `username` sale **siempre** del JWT y ninguna decisión de alcance viene del cuerpo de la
petición: `cod_form` se valida contra los formularios habilitados del usuario.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Annotated, Any

import structlog
from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import Engine
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.prompts import formatear_contexto
from app.agent.runtime import AgenteRuntime, ObservadorDeTurno, ResultadoTurno, ToolEjecutada
from app.api.deps import (
    DependeDeContexto,
    DependeDeEngine,
    DependeDeMemoria,
    DependeDeSesionPg,
    DependeDeSettings,
)
from app.api.schemas import (
    ArtefactoOut,
    GraficoOut,
    LlamadaDeToolOut,
    PeticionDeChat,
    RespuestaDeChat,
    UsoDeTokens,
)
from app.artifacts.store import AlmacenDeArtefactos
from app.config import Settings
from app.core.logging import detalle_del_error, limpiar_contexto, vincular_request_id
from app.core.middleware import request_id_de
from app.db import auditoria_repo, contexto_repo
from app.llm.client import ClienteLLM, get_cliente
from app.memory import session as memoria_sesion
from app.memory.session import ContextoDeConversacion
from app.security.gate import UserContext
from app.tools.base import Artefacto, EstadoDeTurno, ToolContext
from app.tools.registry import (
    EntradaDeAuditoria,
    ToolRegistry,
    auditoria_compuesta,
    auditoria_estructurada,
    construir_registro,
)

_registro = structlog.get_logger("app.api.chat")

router = APIRouter(prefix="/v1", tags=["chat"])

#: Tamaño de los trozos de la respuesta final en el modo SSE.
CARACTERES_POR_TROZO = 90


def get_llm(settings: DependeDeSettings) -> ClienteLLM:
    """Cliente del modelo compartido por el proceso (se sustituye en las pruebas)."""
    return get_cliente(settings)


def _embeddings_del_proceso(settings: Settings) -> Any | None:
    """Cliente de embeddings compartido, solo si el catálogo semántico está activo."""
    if not settings.catalog_semantic_enabled:
        return None
    from app.llm import embeddings as cliente

    return cliente.get_cliente(settings)


def _vector_del_proceso(settings: Settings) -> Any | None:
    """Cliente de Qdrant compartido, solo si el índice vectorial está activo."""
    if not settings.vector_enabled:
        return None
    from app.vector import qdrant as indice

    return indice.get_cliente(settings)


DependeDeLLM = Annotated[ClienteLLM, Depends(get_llm)]


def marcar_request_id(request: Request) -> str:
    """Identificador del turno: el de la cabecera (saneado) o uno nuevo.

    Delega en el middleware para que **haya una sola** implementación: el identificador del chat y
    el de la cabecera `X-Request-ID` de la respuesta tienen que ser el mismo siempre.
    """
    identificador = request_id_de(request)
    vincular_request_id(identificador)
    return identificador


def _artefacto_out(artefacto: Artefacto) -> ArtefactoOut:
    """Artefacto tal como lo ve el cliente (con la URL de descarga ya resuelta)."""
    return ArtefactoOut(
        id=str(artefacto.id or ""),
        kind=artefacto.kind,
        mime=artefacto.mime,
        url=artefacto.url or f"/v1/artifacts/{artefacto.id}",
        title=artefacto.titulo,
    )


def _bloque_de_memoria(largo_plazo: str, resumen: str) -> str | None:
    """Une la memoria del usuario y el resumen de la sesión en un solo bloque para el prompt."""
    partes = [bloque for bloque in (largo_plazo, resumen) if bloque]
    return "\n\n".join(partes) if partes else None


class Turno:
    """Un turno del agente: lo que necesita para prepararse, ejecutarse y cerrarse."""

    def __init__(
        self,
        *,
        peticion: PeticionDeChat,
        contexto: UserContext,
        sesion: AsyncSession,
        engine: Engine | None,
        settings: Settings,
        cliente: ClienteLLM,
        memoria: Any,
        request_id: str,
    ) -> None:
        self.peticion = peticion
        self.contexto = contexto
        self.sesion = sesion
        self.engine = engine
        self.settings = settings
        self.cliente = cliente
        self.memoria = memoria
        self.request_id = request_id
        self.entradas: list[EntradaDeAuditoria] = []
        self.correlativo: str | None = None
        self.preparado: ContextoDeConversacion | None = None
        self.memoria_en_prompt = ""
        self.contexto_en_prompt: str | None = None

    # ------------------------------------------------------------------ preparar

    async def preparar(self) -> None:
        """Conversación, memoria de largo plazo y pregunta guardada."""
        preparado = await memoria_sesion.preparar(
            self.sesion,
            self.settings,
            username=self.contexto.username,
            cod_form=self.peticion.cod_form,
            conversacion_id=self.peticion.conversation_id,
            resumidor=self.cliente,
        )
        self.preparado = preparado

        # Memoria de largo plazo: si no está disponible, el turno sigue igual (es un extra).
        if self.memoria is not None:
            try:
                self.memoria_en_prompt = await self.memoria.bloque_para_el_prompt(
                    self.peticion.message
                )
            except Exception as exc:
                _registro.warning("memoria_no_disponible", error=type(exc).__name__)

        # Reglas y asunciones del formulario activo, para el prompt (T10.3/D78). Es dato del
        # formulario (compartido) y se inyecta por debajo del bloque normativo.
        self.contexto_en_prompt = await self._contexto_del_formulario()

        await memoria_sesion.registrar_pregunta(
            self.sesion, preparado.conversacion_id, self.peticion.message
        )

    async def _contexto_del_formulario(self) -> str | None:
        """Bloque de reglas/asunciones del formulario activo (T10.3/D78).

        Es **dato del formulario** (compartido) y vive en una caché de proceso: se carga de
        PostgreSQL la primera vez que se pregunta por ese formulario en esta instancia (el TTL
        cubre un cambio hecho a mano; la administración invalida la caché al escribir). Un fallo
        aquí **no** tumba el turno: el formulario se comporta como si no tuviera contexto.
        """
        limite = int(self.settings.contexto_max_caracteres)
        if limite <= 0:
            return None
        cod_form = self.peticion.cod_form
        try:
            if not contexto_repo.esta_cargado(cod_form):
                await contexto_repo.refrescar(self.sesion, cod_form=cod_form)
        except Exception as exc:  # pragma: no cover - la caché no impide responder
            _registro.warning("contexto_no_disponible", error=type(exc).__name__)
            return None
        return formatear_contexto(contexto_repo.reglas(cod_form), max_caracteres=limite)

    # ------------------------------------------------------------------ contexto

    def _preparado(self) -> ContextoDeConversacion:
        """Contexto de la conversación (existe desde que el turno se prepara)."""
        if self.preparado is None:  # pragma: no cover - salvaguarda de orden de llamadas
            raise RuntimeError("El turno no se ha preparado.")
        return self.preparado

    def contexto_de_tools(self) -> ToolContext:
        """Contexto de las tools: lo privilegiado lo pone el servidor, nunca el LLM."""
        preparado = self._preparado()
        estado = EstadoDeTurno(
            cod_form=preparado.estado.get("cod_form") or self.peticion.cod_form,
            correlativo=preparado.estado.get("correlativo"),
            resultados=dict(preparado.estado.get("resultados") or {}),
        )
        return ToolContext(
            username=self.contexto.username,
            user_context=self.contexto,
            settings=self.settings,
            engine=self.engine,
            estado=estado,
            es_aprobador=self.contexto.es_aprobador,
            request_id=self.request_id,
            conversacion_id=preparado.conversacion_id,
            memoria=self.memoria,
            # El catálogo semántico (Fase 6) usa los clientes compartidos del proceso: es una
            # capacidad del servidor, no algo que dependa de la memoria del usuario.
            embeddings=_embeddings_del_proceso(self.settings),
            vector=_vector_del_proceso(self.settings),
            # Artefactos (Fase 9): la tool pide **guardar** unos bytes y recibe la referencia
            # descargable; el archivo queda con dueño y caducidad (RF-13).
            almacen=AlmacenDeArtefactos(
                self.sesion, self.settings, username=self.contexto.username
            ),
        )

    # ------------------------------------------------------------------ ejecutar

    def registro(self) -> ToolRegistry:
        """Registro de tools cuya auditoría se acumula en este turno."""
        return construir_registro(
            self.settings,
            auditoria=auditoria_compuesta(auditoria_estructurada, self.entradas.append),
        )

    async def ejecutar(
        self, ctx: ToolContext, *, observador: ObservadorDeTurno | None = None
    ) -> ResultadoTurno:
        """Ejecuta el bucle del agente y deja el estado de trabajo del turno."""
        preparado = self._preparado()
        runtime = AgenteRuntime(self.settings, cliente=self.cliente, registro=self.registro())

        resultado = await runtime.responder(
            self.peticion.message,
            ctx,
            cod_form=self.peticion.cod_form,
            historial=preparado.historial,
            memoria=_bloque_de_memoria(self.memoria_en_prompt, preparado.bloque_de_resumen),
            contexto=self.contexto_en_prompt,
            observador=observador,
        )
        # El correlativo del turno se guarda para que el siguiente resuelva «¿y en X?».
        self.correlativo = ctx.estado.correlativo or self.correlativo
        return resultado

    # ------------------------------------------------------------------ cerrar

    async def cerrar(self, resultado: ResultadoTurno) -> RespuestaDeChat:
        """Guarda respuesta, estado y auditoría, y devuelve el documento de la API."""
        preparado = self._preparado()
        estado = dict(preparado.estado)
        estado["cod_form"] = self.peticion.cod_form
        if self.correlativo:
            estado["correlativo"] = self.correlativo

        mensaje_id = await memoria_sesion.registrar_respuesta(
            self.sesion,
            preparado.conversacion_id,
            texto=resultado.respuesta,
            tokens_prompt=resultado.tokens_prompt,
            tokens_completion=resultado.tokens_completitud,
            estado=estado,
        )
        await self._auditar()

        return RespuestaDeChat(
            conversation_id=preparado.conversacion_id,
            message_id=mensaje_id,
            answer=resultado.respuesta,
            tool_calls=[
                LlamadaDeToolOut(
                    name=llamada.nombre, ok=llamada.ok, error=llamada.error, ms=llamada.ms
                )
                for llamada in resultado.tool_calls
            ],
            artifacts=[_artefacto_out(artefacto) for artefacto in resultado.artifacts],
            charts=[GraficoOut(**grafico) for grafico in resultado.graficos],
            usage=UsoDeTokens(
                prompt_tokens=resultado.tokens_prompt,
                completion_tokens=resultado.tokens_completitud,
            ),
            request_id=self.request_id,
        )

    async def _auditar(self) -> None:
        """Persiste las ejecuciones del turno. Un fallo aquí no invalida la respuesta."""
        try:
            await auditoria_repo.registrar(
                self.sesion, self.entradas, conversacion_id=self._preparado().conversacion_id
            )
        except Exception as exc:
            _registro.warning("auditoria_no_persistida", error=type(exc).__name__)


async def construir_turno(
    *,
    peticion: PeticionDeChat,
    request: Request,
    contexto: UserContext,
    sesion: AsyncSession,
    engine: Engine | None,
    settings: Settings,
    cliente: ClienteLLM,
    memoria: Any,
) -> Turno:
    """Valida el alcance, marca el `request_id` y deja el turno preparado."""
    contexto.exigir_acceso(peticion.cod_form)
    turno = Turno(
        peticion=peticion,
        contexto=contexto,
        sesion=sesion,
        engine=engine,
        settings=settings,
        cliente=cliente,
        memoria=memoria,
        request_id=marcar_request_id(request),
    )
    await turno.preparar()
    return turno


@router.post(
    "/chat",
    summary="Pregunta al agente",
    # Se documenta la respuesta JSON aunque el endpoint pueda devolver SSE: sin `response_model`,
    # el contrato abierto salía con un esquema **vacío** y el front no podía generar tipos (ni ver
    # `message_id`, que es lo que necesita para valorar). Cuando se devuelve un `StreamingResponse`
    # FastAPI lo entrega tal cual y no intenta validarlo contra este modelo.
    response_model=RespuestaDeChat,
    responses={
        200: {
            "description": (
                "Respuesta del agente. Con `stream=true` el CUERPO es `text/event-stream` "
                "(eventos `tool_start`, `tool_end`, `artifact`, `token` y `done`), aunque el "
                "estado HTTP sea 200 en ambos casos."
            ),
            "content": {
                "text/event-stream": {
                    "schema": {"type": "string"},
                    "example": 'data: {"type": "token", "text": "Hay 36 comprobantes "}\n\n',
                }
            },
        }
    },
)
async def chat(
    peticion: PeticionDeChat,
    request: Request,
    contexto: DependeDeContexto,
    sesion: DependeDeSesionPg,
    memoria: DependeDeMemoria,
    engine: DependeDeEngine,
    settings: DependeDeSettings,
    cliente: DependeDeLLM,
) -> RespuestaDeChat | StreamingResponse:
    """Responde una pregunta sobre los registros del formulario indicado."""
    turno = await construir_turno(
        peticion=peticion,
        request=request,
        contexto=contexto,
        sesion=sesion,
        engine=engine,
        settings=settings,
        cliente=cliente,
        memoria=memoria,
    )
    if peticion.stream:
        return StreamingResponse(
            _eventos(turno),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    ctx = turno.contexto_de_tools()
    resultado = await turno.ejecutar(ctx)
    respuesta = await turno.cerrar(resultado)
    _registro.info(
        "turno_respondido",
        username=contexto.username,
        request_id=turno.request_id,
        conversation_id=str(respuesta.conversation_id),
        tools=[llamada.name for llamada in respuesta.tool_calls],
        ms_tools=sum(llamada.ms for llamada in respuesta.tool_calls),
    )
    return respuesta


# ---------------------------------------------------------------------- SSE


def _sse(evento: dict[str, Any]) -> str:
    """Un evento SSE: `data:` + JSON + línea en blanco."""
    return f"data: {json.dumps(evento, ensure_ascii=False)}\n\n"


class ObservadorSSE:
    """Traduce lo que ocurre en el turno a eventos para el cliente que escucha."""

    def __init__(self, cola: asyncio.Queue[dict[str, Any] | None]) -> None:
        self.cola = cola

    async def tool_start(self, nombre: str) -> None:
        await self.cola.put({"type": "tool_start", "name": nombre})

    async def tool_end(self, ejecutada: ToolEjecutada) -> None:
        await self.cola.put(
            {
                "type": "tool_end",
                "name": ejecutada.nombre,
                "ok": ejecutada.ok,
                "ms": ejecutada.ms,
                "error": ejecutada.error,
            }
        )

    async def artefacto(self, artefacto: Artefacto) -> None:
        await self.cola.put({"type": "artifact", **_artefacto_out(artefacto).model_dump()})

    async def grafico(self, grafico: dict[str, Any]) -> None:
        await self.cola.put({"type": "chart", **GraficoOut(**grafico).model_dump()})


def _trozos(texto: str) -> list[str]:
    """Parte la respuesta en trozos que cortan por palabra (para pintarla mientras llega)."""
    if not texto:
        return []
    trozos: list[str] = []
    actual = ""
    for palabra in texto.split(" "):
        candidato = f"{actual} {palabra}".strip()
        if len(candidato) > CARACTERES_POR_TROZO and actual:
            trozos.append(actual + " ")
            actual = palabra
        else:
            actual = candidato
    if actual:
        trozos.append(actual)
    return trozos


async def _eventos(turno: Turno) -> AsyncIterator[str]:
    """Turno en directo: tools al vuelo y la respuesta en trozos al terminar (D52).

    El turno se ejecuta **como tarea** para poder entregar los eventos según ocurren. La cola se
    cierra siempre con un centinela (`None`) desde un `finally`: si el turno revienta antes de
    emitir nada, el cliente recibe el evento `done` con el error en vez de quedarse esperando un
    evento que ya nunca va a llegar (que es exactamente el fallo que encontró su prueba).
    """
    cola: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
    observador = ObservadorSSE(cola)
    ctx = turno.contexto_de_tools()

    async def ejecutar() -> RespuestaDeChat:
        try:
            resultado = await turno.ejecutar(ctx, observador=observador)
            return await turno.cerrar(resultado)
        finally:
            await cola.put(None)

    tarea = asyncio.create_task(ejecutar())
    try:
        while (evento := await cola.get()) is not None:
            yield _sse(evento)

        respuesta = await tarea
    except Exception as exc:
        # El mensaje va al log acotado (T9.10): con solo el nombre de la excepción, un turno caído
        # es indiagnosticable, y el usuario se queda con un error que nadie puede explicar.
        _registro.warning(
            "turno_sse_fallido",
            error=type(exc).__name__,
            detalle=detalle_del_error(exc),
            request_id=turno.request_id,
        )
        yield _sse({"type": "done", "ok": False, "error": str(exc), "request_id": turno.request_id})
        return
    finally:
        limpiar_contexto()

    for trozo in _trozos(respuesta.answer):
        yield _sse({"type": "token", "text": trozo})

    yield _sse(
        {
            "type": "done",
            "ok": True,
            "conversation_id": str(respuesta.conversation_id),
            "message_id": str(respuesta.message_id),
            "request_id": respuesta.request_id,
            "answer": respuesta.answer,
            "usage": respuesta.usage.model_dump(),
            "tool_calls": [llamada.model_dump() for llamada in respuesta.tool_calls],
            "artifacts": [artefacto.model_dump() for artefacto in respuesta.artifacts],
            "charts": [grafico.model_dump() for grafico in respuesta.charts],
        }
    )
