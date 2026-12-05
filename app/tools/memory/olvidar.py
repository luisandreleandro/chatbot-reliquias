"""Tool `olvidar`: borra memoria de largo plazo del usuario (T4.2c)."""

from __future__ import annotations

import uuid

from app.tools.base import ArgumentosDeTool, Tool, ToolContext, ToolResult
from app.tools.memory.recordar import CODIGO_MEMORIA_NO_DISPONIBLE
from app.tools.registry import herramienta


class ArgsOlvidar(ArgumentosDeTool):
    """Qué olvidar: una entrada concreta o todo lo que coincida con un texto."""

    id: str | None = None
    texto: str | None = None


@herramienta
class OlvidarTool(Tool[ArgsOlvidar]):
    name = "olvidar"
    description = (
        "Borra memoria de largo plazo del usuario: con `id` una entrada concreta (el que devolvió "
        "`recordar` o el listado de memoria) o con `texto` todas las que coincidan. "
        "Úsala cuando diga «olvídalo», «no lo recuerdes más» o corrija algo que guardaste antes. "
        "Si no indica qué olvidar, primero muéstrale lo que tienes guardado y pídele que elija."
    )
    args_model = ArgsOlvidar
    capability = "memory"

    async def run(self, ctx: ToolContext, args: ArgsOlvidar) -> ToolResult:
        if ctx.memoria is None:
            return ToolResult.fallo(
                CODIGO_MEMORIA_NO_DISPONIBLE,
                "La memoria de largo plazo no está disponible en este momento.",
            )

        identificador = _uuid(args.id)
        if args.id and identificador is None:
            return ToolResult.fallo(
                "ARGUMENTO_INVALIDO", "Ese identificador de memoria no es válido."
            )

        if identificador is None and not (args.texto or "").strip():
            entradas = await ctx.memoria.listar(limite=20)
            return ToolResult.fallo(
                "ARGUMENTO_INVALIDO",
                "Dime qué quieres que olvide o elige una de estas entradas.",
                suggestions=[f"{entrada.id}: {entrada.texto}" for entrada in entradas],
            )

        if identificador is not None:
            borradas = await ctx.memoria.olvidar(ids=[identificador])
            if borradas == 0:
                return ToolResult.fallo(
                    "NO_ENCONTRADO", "No tengo guardada ninguna memoria con ese identificador."
                )
            return ToolResult.exito(
                {"olvidadas": borradas}, texto="Hecho: ya no lo tendré en cuenta.", filas=1
            )

        # Por texto: se buscan las coincidencias y se borran (así el usuario no necesita ids).
        coincidencias = await ctx.memoria.recuperar(args.texto or "", limite=10)
        if not coincidencias:
            return ToolResult.fallo(
                "NO_ENCONTRADO",
                "No tengo guardado nada parecido a eso, así que no hay nada que borrar.",
            )
        borradas = await ctx.memoria.olvidar(ids=[entrada.id for entrada in coincidencias])
        return ToolResult.exito(
            {"olvidadas": borradas, "textos": [entrada.texto for entrada in coincidencias]},
            texto=f"Hecho: he olvidado {borradas} entrada(s) de memoria.",
            filas=borradas,
        )


def _uuid(valor: str | None) -> uuid.UUID | None:
    """Identificador válido, o `None` si no lo es."""
    if not valor:
        return None
    try:
        return uuid.UUID(valor)
    except ValueError:
        return None
