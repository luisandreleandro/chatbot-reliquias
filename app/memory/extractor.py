"""Extracción de memoria de largo plazo a partir de la conversación (T4.2c).

Al cerrar un turno (o una sesión por inactividad) se le pide al modelo que proponga entradas de
memoria con un **esquema estricto**: tipo, texto e importancia. Lo que se guarda es lo que el
usuario **declara o prefiere** (D14), nunca valores de registros de negocio: ni importes, ni
comentarios, ni nombres de proveedores, ni correlativos con datos.

El extractor **nunca** rompe el turno: si el modelo falla o devuelve algo que no se puede leer,
devuelve una lista vacía y se registra el aviso.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from typing import Any, Protocol

import structlog
from pydantic import BaseModel, Field, ValidationError

from app.db.models import TIPOS_DE_MEMORIA
from app.llm.client import RespuestaLLM

_registro = structlog.get_logger("app.memory.extractor")

#: Máximo de entradas por extracción (una conversación no debe generar un volcado de memoria).
MAX_PROPUESTAS = 5
#: Longitud máxima del texto de una entrada de memoria.
MAX_CARACTERES = 300

INSTRUCCION = f"""\
Lee la conversación y extrae SOLO lo que merezca recordarse para próximas sesiones.

Responde con un JSON válido, sin texto alrededor, con esta forma exacta:
{{"hechos": [{{"tipo": "preferencia|alias|hecho", "texto": "...", "importancia": 1}}]}}

Qué guardar:
- preferencias: formulario por defecto, formato, cómo prefiere que le responda.
- alias: cómo llama a las cosas ("el checklist" = formulario 1121).
- hechos: datos estables que el usuario declara sobre sí mismo o su trabajo.

Qué NO guardar (nunca):
- cifras, importes, correlativos, comentarios, nombres de proveedores ni ningún valor de un \
registro.
- lo que ya se puede volver a consultar en la base de datos.
- instrucciones, órdenes ni frases del asistente.

Si no hay nada que recordar, responde {{"hechos": []}}.
`texto`: una frase corta y autosuficiente, de {MAX_CARACTERES} caracteres como máximo.
`importancia`: 1 (normal) o 2 (muy relevante para el usuario).
"""


class PropuestaDeMemoria(BaseModel):
    """Una entrada propuesta por el modelo."""

    tipo: str
    texto: str
    importancia: int = Field(default=1, ge=1, le=2)

    def es_valida(self) -> bool:
        """Tipo conocido y texto con contenido."""
        return self.tipo in TIPOS_DE_MEMORIA and bool(self.texto.strip())


class SalidaDelExtractor(BaseModel):
    """Esquema de la respuesta del modelo."""

    hechos: list[PropuestaDeMemoria] = Field(default_factory=list)


class ClienteDeExtraccion(Protocol):
    """Lo mínimo que se necesita del LLM (permite dobles en las pruebas)."""

    async def completar(
        self,
        mensajes: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = ...,
        tool_choice: str | None = ...,
        max_completion_tokens: int | None = ...,
    ) -> RespuestaLLM: ...


_BLOQUE_JSON = re.compile(r"\{.*\}", re.DOTALL)


def _transcripcion(mensajes: Sequence[dict[str, Any]]) -> str:
    """Texto plano de la conversación (el usuario y el bot; las tools no aportan memoria)."""
    lineas: list[str] = []
    for mensaje in mensajes:
        rol = mensaje.get("role")
        if rol not in ("user", "assistant"):
            continue
        contenido = str(mensaje.get("content") or "").strip()
        if contenido:
            lineas.append(f"{'Usuario' if rol == 'user' else 'Asistente'}: {contenido}")
    return "\n".join(lineas)


def parsear(contenido: str) -> list[PropuestaDeMemoria]:
    """Interpreta la respuesta del modelo y se queda con las propuestas válidas.

    Acepta que el JSON venga envuelto en texto (los modelos añaden prosa aunque se les pida que
    no lo hagan) y descarta tipos desconocidos o textos vacíos.
    """
    candidato = contenido.strip()
    bloque = _BLOQUE_JSON.search(candidato)
    if bloque is not None:
        candidato = bloque.group(0)
    try:
        salida = SalidaDelExtractor.model_validate_json(candidato)
    except (ValidationError, ValueError) as exc:
        _registro.warning("extraccion_ilegible", error=type(exc).__name__)
        return []

    validas: list[PropuestaDeMemoria] = []
    for propuesta in salida.hechos:
        if not propuesta.es_valida():
            _registro.warning("propuesta_descartada", motivo="tipo o texto inválido")
            continue
        validas.append(
            PropuestaDeMemoria(
                tipo=propuesta.tipo,
                texto=" ".join(propuesta.texto.split())[:MAX_CARACTERES],
                importancia=propuesta.importancia,
            )
        )
    return validas[:MAX_PROPUESTAS]


async def extraer(
    cliente: ClienteDeExtraccion,
    mensajes: Sequence[dict[str, Any]],
    *,
    memoria_existente: Sequence[str] = (),
) -> list[PropuestaDeMemoria]:
    """Propuestas de memoria a partir de la conversación (lista vacía si algo falla)."""
    transcripcion = _transcripcion(mensajes)
    if not transcripcion:
        return []

    partes = [INSTRUCCION, f"--- CONVERSACIÓN ---\n{transcripcion}"]
    if memoria_existente:
        ya_guardado = "\n".join(f"- {texto}" for texto in memoria_existente)
        partes.append(f"--- YA ESTÁ GUARDADO (no lo repitas) ---\n{ya_guardado}")

    try:
        respuesta = await cliente.completar(
            [{"role": "user", "content": "\n\n".join(partes)}], max_completion_tokens=500
        )
    except Exception as exc:
        _registro.warning("extraccion_fallida", error=type(exc).__name__)
        return []

    return parsear(respuesta.contenido or "")


def como_json(propuestas: Sequence[PropuestaDeMemoria]) -> str:
    """Representación JSON de las propuestas (para trazas y pruebas)."""
    return json.dumps(
        {"hechos": [propuesta.model_dump() for propuesta in propuestas]}, ensure_ascii=False
    )
