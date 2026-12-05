"""Repositorio de la memoria de largo plazo en PostgreSQL (T4.2c).

PostgreSQL es la **fuente de verdad** de la memoria: Qdrant solo indexa los embeddings para la
búsqueda semántica (D14). Así, si Qdrant no responde, la memoria sigue siendo consultable con el
índice trigram (`pg_trgm`) y nada se pierde.

Todo método filtra por `username` (RF-24) y **nunca** se guardan valores de registros de negocio:
la memoria guarda preferencias, alias, hechos declarados y resúmenes.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CursorResult, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import MemoriaUsuario


def _a_dict(fila: MemoriaUsuario) -> dict[str, Any]:
    """Entrada de memoria lista para consumir (sin exponer el ORM)."""
    return {
        "id": fila.id,
        "tipo": fila.tipo,
        "texto": fila.texto,
        "importancia": fila.importancia,
        "origen": fila.origen,
        "creada_en": fila.creada_en,
        "expira_en": fila.expira_en,
    }


async def guardar(
    sesion: AsyncSession,
    username: str,
    *,
    tipo: str,
    texto: str,
    importancia: int = 1,
    origen: str = "tool",
    conversacion_id: uuid.UUID | None = None,
    vector_id: uuid.UUID | None = None,
    expira_en: datetime | None = None,
) -> MemoriaUsuario:
    """Guarda una entrada de memoria y la devuelve."""
    entrada = MemoriaUsuario(
        username=username,
        tipo=tipo,
        texto=texto,
        importancia=importancia,
        origen=origen,
        conversacion_id=conversacion_id,
        vector_id=vector_id,
        expira_en=expira_en,
    )
    sesion.add(entrada)
    await sesion.flush()
    return entrada


async def listar(
    sesion: AsyncSession,
    username: str,
    *,
    tipos: list[str] | None = None,
    limite: int = 100,
) -> list[dict[str, Any]]:
    """Memoria del usuario, de lo más importante y reciente a lo más antiguo."""
    consulta = (
        select(MemoriaUsuario)
        .where(MemoriaUsuario.username == username)
        .order_by(
            MemoriaUsuario.importancia.desc(),
            MemoriaUsuario.creada_en.desc(),
            MemoriaUsuario.id.desc(),
        )
        .limit(max(1, limite))
    )
    if tipos:
        consulta = consulta.where(MemoriaUsuario.tipo.in_(tipos))
    filas = (await sesion.execute(consulta)).scalars()
    return [_a_dict(fila) for fila in filas]


async def obtener(
    sesion: AsyncSession, username: str, memoria_id: uuid.UUID
) -> dict[str, Any] | None:
    """Una entrada concreta, solo si es del usuario."""
    fila = await sesion.scalar(
        select(MemoriaUsuario).where(
            MemoriaUsuario.id == memoria_id, MemoriaUsuario.username == username
        )
    )
    return _a_dict(fila) if fila is not None else None


async def buscar_por_texto(
    sesion: AsyncSession,
    username: str,
    texto: str,
    *,
    limite: int = 5,
) -> list[dict[str, Any]]:
    """Búsqueda difusa con el índice trigram (`pg_trgm`).

    Es la **alternativa** a Qdrant (D14): se usa cuando no hay embeddings o el servicio vectorial
    no responde, y también para deduplicar antes de guardar. Mezcla dos criterios: similitud
    trigram (`%`) y coincidencia parcial de texto (`ILIKE`), porque una frase corta («1092») no
    alcanza el umbral de similitud pero sí interesa.
    """
    consulta_limpia = " ".join(texto.split())
    if not consulta_limpia:
        return []
    patron = f"%{consulta_limpia}%"
    filas = (
        await sesion.execute(
            select(MemoriaUsuario)
            .where(
                MemoriaUsuario.username == username,
                or_(
                    MemoriaUsuario.texto.op("%")(consulta_limpia),
                    MemoriaUsuario.texto.ilike(patron),
                ),
            )
            .order_by(
                func.similarity(MemoriaUsuario.texto, consulta_limpia).desc(),
                MemoriaUsuario.importancia.desc(),
            )
            .limit(max(1, limite))
        )
    ).scalars()
    return [_a_dict(fila) for fila in filas]


async def borrar(
    sesion: AsyncSession,
    username: str,
    *,
    ids: list[uuid.UUID] | None = None,
) -> int:
    """Borra memoria del usuario (toda o la indicada) y devuelve cuántas entradas borró.

    Los identificadores se combinan **con** el filtro de usuario: un id ajeno no borra nada.
    """
    consulta = delete(MemoriaUsuario).where(MemoriaUsuario.username == username)
    if ids is not None:
        consulta = consulta.where(MemoriaUsuario.id.in_(ids))
    resultado = await sesion.execute(consulta)
    return int(resultado.rowcount) if isinstance(resultado, CursorResult) else 0


async def marcar_vector(
    sesion: AsyncSession, username: str, memoria_id: uuid.UUID, vector_id: uuid.UUID
) -> None:
    """Anota el identificador del punto en Qdrant (para poder borrarlo después)."""
    fila = await sesion.scalar(
        select(MemoriaUsuario).where(
            MemoriaUsuario.id == memoria_id, MemoriaUsuario.username == username
        )
    )
    if fila is not None:
        fila.vector_id = vector_id
        await sesion.flush()
