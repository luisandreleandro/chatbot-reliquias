"""Endpoints de memoria de largo plazo (T4.2c): ver y borrar lo que el bot recuerda.

`GET /v1/memory` deja al usuario ver qué se ha guardado sobre él (transparencia: si no le gusta,
lo borra) y `DELETE /v1/memory` borra todo o solo lo indicado. Siempre del propio usuario: el
`username` sale del JWT, nunca del cuerpo de la petición.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Query

from app.api.deps import DependeDeContexto, DependeDeMemoria
from app.core.errors import NoEncontrado

router = APIRouter(prefix="/v1", tags=["memoria"])


def _como_documento(entrada: Any) -> dict[str, Any]:
    return {
        "id": str(entrada.id),
        "tipo": entrada.tipo,
        "texto": entrada.texto,
        "importancia": entrada.importancia,
        "origen": entrada.origen,
    }


@router.get("/memory", summary="Memoria de largo plazo del usuario")
async def listar_memoria(
    memoria: DependeDeMemoria,
    contexto: DependeDeContexto,
    tipos: Annotated[list[str] | None, Query(description="Filtra por tipo de memoria")] = None,
    limite: Annotated[int, Query(ge=1, le=200)] = 50,
) -> dict[str, Any]:
    """Lista lo que el bot recuerda del usuario autenticado."""
    entradas = await memoria.listar(tipos=tipos, limite=limite)

    return {
        "username": contexto.username,
        "total": len(entradas),
        "entradas": [_como_documento(entrada) for entrada in entradas],
    }


@router.delete("/memory", summary="Borra memoria de largo plazo")
async def borrar_memoria(
    memoria: DependeDeMemoria,
    contexto: DependeDeContexto,
    ids: Annotated[
        list[uuid.UUID] | None, Query(description="Entradas concretas; sin `ids`, borra todo")
    ] = None,
) -> dict[str, Any]:
    """Borra la memoria indicada (o toda la del usuario) en PostgreSQL y en el índice vectorial."""
    borradas = await memoria.olvidar(ids=ids)

    return {"username": contexto.username, "borradas": borradas}


@router.delete("/memory/{memoria_id}", summary="Borra una entrada de memoria")
async def borrar_entrada(
    memoria_id: uuid.UUID,
    memoria: DependeDeMemoria,
    contexto: DependeDeContexto,
) -> dict[str, Any]:
    """Borra una entrada concreta (un id ajeno no borra nada: 404, como si no existiera)."""
    borradas = await memoria.olvidar(ids=[memoria_id])
    if borradas == 0:
        raise NoEncontrado("No tengo guardada esa entrada de memoria.")

    return {"username": contexto.username, "borradas": borradas}
