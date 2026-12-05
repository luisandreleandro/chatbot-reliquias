"""Tool `recordar`: guarda algo en la memoria de largo plazo del usuario (T4.2c)."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from app.db.models import TIPOS_DE_MEMORIA
from app.tools.base import ArgumentosDeTool, Tool, ToolContext, ToolResult
from app.tools.registry import herramienta

#: Código de error cuando el contexto no trae memoria (feature apagada o sin sesión de PG).
CODIGO_MEMORIA_NO_DISPONIBLE = "MEMORIA_NO_DISPONIBLE"
#: Tipos que el agente puede pedir (los mismos que entiende la memoria).
TIPOS_QUE_PROPONE_EL_AGENTE = tuple(TIPOS_DE_MEMORIA)


class ArgsRecordar(ArgumentosDeTool):
    """Qué recordar y con qué etiqueta."""

    texto: str
    tipo: Literal["preferencia", "alias", "hecho"] = "hecho"
    importancia: int = Field(default=1, ge=1, le=2)


@herramienta
class RecordarTool(Tool[ArgsRecordar]):
    name = "recordar"
    description = (
        "Guarda en la memoria del usuario algo que él mismo declara y que sirve para próximas "
        "sesiones: una preferencia («prefiero las fechas de registro»), un alias («cuando digo el "
        "checklist me refiero al formulario 1121») o un hecho estable sobre su trabajo. "
        "Úsala solo cuando el usuario lo pida o diga explícitamente algo que quiera que recuerdes. "
        "Nunca guardes valores de registros (importes, comentarios, correlativos ni nombres de "
        "proveedores): eso se consulta siempre en la base de datos."
    )
    args_model = ArgsRecordar
    capability = "memory"

    async def run(self, ctx: ToolContext, args: ArgsRecordar) -> ToolResult:
        if ctx.memoria is None:
            return ToolResult.fallo(
                CODIGO_MEMORIA_NO_DISPONIBLE,
                "La memoria de largo plazo no está disponible en este momento.",
            )
        if not args.texto.strip():
            return ToolResult.fallo("ARGUMENTO_INVALIDO", "Indica qué quieres que recuerde.")

        entrada = await ctx.memoria.recordar(
            args.texto, tipo=args.tipo, importancia=args.importancia, origen="tool"
        )
        if entrada is None:
            return ToolResult.fallo("ARGUMENTO_INVALIDO", "No hay nada que recordar en ese texto.")

        return ToolResult.exito(
            {"id": str(entrada.id), "tipo": entrada.tipo, "texto": entrada.texto},
            texto=f"Lo recordaré: {entrada.texto}",
            filas=1,
        )
