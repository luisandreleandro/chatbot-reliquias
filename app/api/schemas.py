"""Esquemas de entrada/salida de la API (T4.4).

Los nombres son los del contrato de `02_DISENO §6`: el cliente Angular 20 los consume tal cual. Los
límites se validan aquí (Pydantic) y no en el prompt: un mensaje de 2000 caracteres es el tope, y
`cod_form` es obligatorio porque **todo** el alcance del agente se define por formulario (RF-19).
"""

from __future__ import annotations

import uuid

from pydantic import BaseModel, ConfigDict, Field

#: Tope del mensaje del usuario (02_DISENO §6). El límite protege el prompt y el coste del turno.
MAX_CARACTERES_MENSAJE = 2000


class PeticionDeChat(BaseModel):
    """Lo que envía el cliente para hacer una pregunta."""

    model_config = ConfigDict(extra="forbid")

    cod_form: int = Field(description="Formulario activo; el alcance del bot se limita a él.")
    message: str = Field(min_length=1, max_length=MAX_CARACTERES_MENSAJE)
    conversation_id: uuid.UUID | None = Field(
        default=None, description="Sesión previa; si no es del usuario se abre una nueva."
    )
    stream: bool = False


class LlamadaDeToolOut(BaseModel):
    """Una herramienta que el agente usó para responder."""

    name: str
    ok: bool
    error: str | None = None
    ms: int = 0


class ArtefactoOut(BaseModel):
    """Archivo generado por una tool (Fase 9); la descarga va por `/v1/artifacts/{id}`."""

    id: str
    kind: str
    mime: str
    url: str
    title: str = ""


class SerieDeGraficoOut(BaseModel):
    """Una serie del gráfico: su nombre, sus cifras y la etiqueta de cada punto."""

    titulo: str = ""
    data: list[float] = Field(default_factory=list)
    etiquetas: list[str] = Field(default_factory=list)


class GraficoOut(BaseModel):
    """Gráfico para que lo **dibuje el cliente** (T9.18).

    Es el contrato que consume el frontend: tipo (`bar`/`pie`/`line`), título y series. El servidor
    no manda imágenes para pintar en pantalla: manda los datos y el cliente dibuja.
    """

    tipo: str
    titulo: str = ""
    series: list[SerieDeGraficoOut] = Field(default_factory=list)


class UsoDeTokens(BaseModel):
    """Consumo del turno (para métricas y control de coste)."""

    prompt_tokens: int = 0
    completion_tokens: int = 0


class RespuestaDeChat(BaseModel):
    """Respuesta del agente."""

    conversation_id: uuid.UUID
    message_id: uuid.UUID = Field(
        description=(
            "Identificador del mensaje guardado con la respuesta. Es lo que hay que enviar en "
            "`POST /v1/feedback` para valorarla: sin él, el cliente no tiene forma de decir "
            "**a qué** respuesta se refiere."
        )
    )
    answer: str
    tool_calls: list[LlamadaDeToolOut] = Field(default_factory=list)
    artifacts: list[ArtefactoOut] = Field(default_factory=list)
    charts: list[GraficoOut] = Field(default_factory=list)
    usage: UsoDeTokens = Field(default_factory=UsoDeTokens)
    request_id: str


class PeticionDeFeedback(BaseModel):
    """Valoración de una respuesta (US-11)."""

    model_config = ConfigDict(extra="forbid")

    conversation_id: uuid.UUID
    message_id: uuid.UUID
    rating: int = Field(ge=-1, le=1)
    comment: str | None = Field(default=None, max_length=1000)
