"""Memoria vectorial en Qdrant (T4.2b).

Qdrant guarda los **embeddings** de la memoria de largo plazo; PostgreSQL sigue siendo la fuente
de verdad (`memoria_usuario`). Cada punto lleva `username` en el payload y **todas** las consultas
pasan por aquí: este módulo es el único sitio que construye filtros y los construye **siempre**
con `username`, de modo que no se puede consultar ni borrar memoria de otro usuario (RF-24).

Regla de contenido: solo se guarda texto de memoria (preferencias, alias, hechos declarados y
resúmenes). **Nunca** valores de registros de negocio (D14).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import structlog
from qdrant_client import AsyncQdrantClient, models

from app.config import Settings, get_settings
from app.core.errors import ErrorDependencia

_registro = structlog.get_logger("app.vector")

#: Colección de memoria de largo plazo (una por usuario en el filtro, no una colección por usuario).
COLECCION_MEMORIA = "memoria_usuario"

_cliente: AsyncQdrantClient | None = None


def get_cliente(settings: Settings | None = None) -> AsyncQdrantClient:
    """Cliente compartido del proceso (se construye en el primer uso)."""
    global _cliente
    if _cliente is None:
        configuracion = settings or get_settings()
        api_key = (
            configuracion.qdrant_api_key.get_secret_value()
            if configuracion.qdrant_api_key
            else None
        )
        _cliente = AsyncQdrantClient(url=configuracion.qdrant_url, api_key=api_key, timeout=10)
    return _cliente


async def cerrar_cliente() -> None:
    """Cierra la conexión (lifespan de la aplicación y pruebas)."""
    global _cliente
    if _cliente is not None:
        await _cliente.close()
    _cliente = None


async def disponible(cliente: AsyncQdrantClient | None = None) -> bool:
    """¿Qdrant responde? (lo usa la degradación a PostgreSQL, D14; nunca lanza)."""
    try:
        await (cliente or get_cliente()).get_collections()
    except Exception:  # pragma: no cover - depende del entorno
        return False
    return True


async def asegurar_coleccion(
    cliente: AsyncQdrantClient | None = None,
    *,
    dimension: int | None = None,
    coleccion: str = COLECCION_MEMORIA,
) -> None:
    """Crea la colección si no existe (distancia coseno, la que usa OpenAI).

    Sirve para **cualquier** colección del proyecto (`memoria_usuario`, `catalogo_campos`):
    todas comparten dimensión y distancia porque todas se llenan con el mismo modelo de
    embeddings.

    **Verifica la dimensión de una colección ya existente** y falla con un mensaje claro si no
    coincide: Qdrant no admite vectores de otro tamaño, así que un desajuste hace que **todas**
    las indexaciones y búsquedas devuelvan 400. Sin esta comprobación el fallo es invisible —la
    memoria cae al índice trigram y parece funcionar— y el vectorial queda inservible sin que
    nadie se entere (pasó de verdad: la colección del compose se creó con dimensión 8 desde una
    prueba de integración y la memoria nunca llegó a indexarse).
    """
    api = cliente or get_cliente()
    tamano = dimension or int(get_settings().embeddings_vector_size)
    if await api.collection_exists(coleccion):
        _verificar_dimension(await api.get_collection(coleccion), tamano, coleccion)
        return
    await api.create_collection(
        collection_name=coleccion,
        vectors_config=models.VectorParams(size=tamano, distance=models.Distance.COSINE),
    )
    _registro.info("coleccion_creada", coleccion=coleccion, dimension=tamano)


def _verificar_dimension(info: Any, esperada: int, coleccion: str = COLECCION_MEMORIA) -> None:
    """Comprueba que la colección existente use la dimensión esperada."""
    parametros = getattr(getattr(info, "config", None), "params", None)
    vectores = getattr(parametros, "vectors", None)
    actual = getattr(vectores, "size", None)
    if actual is None:  # colección con vectores con nombre: no es nuestro caso
        return
    if int(actual) != int(esperada):
        _registro.error("coleccion_dimension_distinta", esperada=esperada, actual=actual)
        raise ErrorDependencia(
            f"La colección '{coleccion}' tiene vectores de {actual} dimensiones y la "
            f"configuración espera {esperada}: hay que recrearla (o ajustar "
            f"EMBEDDINGS_VECTOR_SIZE) antes de usar el índice vectorial."
        )


def filtro_de_usuario(username: str) -> models.Filter:
    """Filtro obligatorio de toda consulta de memoria: solo los puntos de ese usuario."""
    return models.Filter(
        must=[models.FieldCondition(key="username", match=models.MatchValue(value=username))]
    )


@dataclass(frozen=True, slots=True)
class PuntoDeMemoria:
    """Entrada de memoria lista para subir a Qdrant."""

    vector: list[float]
    username: str
    texto: str
    tipo: str
    pg_id: uuid.UUID | None = None
    importancia: int = 1
    creada_en: datetime | None = None
    punto_id: uuid.UUID = field(default_factory=uuid.uuid4)

    def payload(self) -> dict[str, Any]:
        """Payload del punto: sin valores de registros, solo la memoria del usuario."""
        return {
            "username": self.username,
            "tipo": self.tipo,
            "texto": self.texto,
            "pg_id": str(self.pg_id) if self.pg_id else None,
            "importancia": self.importancia,
            "creada_en": self.creada_en.isoformat() if self.creada_en else None,
        }


async def guardar(
    puntos: Sequence[PuntoDeMemoria], cliente: AsyncQdrantClient | None = None
) -> int:
    """Sube (o reemplaza) puntos de memoria. Devuelve cuántos se guardaron."""
    if not puntos:
        return 0
    api = cliente or get_cliente()
    await asegurar_coleccion(api, dimension=len(puntos[0].vector))
    await api.upsert(
        collection_name=COLECCION_MEMORIA,
        points=[
            models.PointStruct(id=str(punto.punto_id), vector=punto.vector, payload=punto.payload())
            for punto in puntos
        ],
        wait=True,
    )
    return len(puntos)


async def buscar(
    username: str,
    vector: list[float],
    *,
    limite: int = 5,
    tipos: Sequence[str] | None = None,
    min_score: float | None = None,
    cliente: AsyncQdrantClient | None = None,
) -> list[dict[str, Any]]:
    """Memoria más parecida del usuario (nunca la de otro: el filtro es obligatorio).

    `min_score` descarta los puntos poco parecidos: la búsqueda siempre devuelve los más cercanos,
    aunque no tengan relación con la consulta.
    """
    api = cliente or get_cliente()
    if not await api.collection_exists(COLECCION_MEMORIA):
        return []

    condiciones: list[models.Condition] = [
        models.FieldCondition(key="username", match=models.MatchValue(value=username))
    ]
    if tipos:
        condiciones.append(
            models.FieldCondition(key="tipo", match=models.MatchAny(any=list(tipos)))
        )

    resultado = await api.query_points(
        collection_name=COLECCION_MEMORIA,
        query=vector,
        limit=max(1, limite),
        query_filter=models.Filter(must=condiciones),
        score_threshold=min_score,
        with_payload=True,
    )
    return [
        {"punto_id": str(punto.id), "score": punto.score, **(punto.payload or {})}
        for punto in resultado.points
    ]


async def borrar(
    username: str,
    *,
    pg_ids: Sequence[uuid.UUID] | None = None,
    cliente: AsyncQdrantClient | None = None,
) -> None:
    """Borra memoria del usuario (todos sus puntos o solo los de esas filas de PostgreSQL).

    Los identificadores se combinan **con** el filtro de usuario: un id ajeno no borra nada.
    """
    api = cliente or get_cliente()
    if not await api.collection_exists(COLECCION_MEMORIA):
        return

    conditions: list[models.Condition] = [
        models.FieldCondition(key="username", match=models.MatchValue(value=username))
    ]
    if pg_ids:
        conditions.append(
            models.FieldCondition(key="pg_id", match=models.MatchAny(any=[str(i) for i in pg_ids]))
        )

    await api.delete(
        collection_name=COLECCION_MEMORIA,
        points_selector=models.FilterSelector(filter=models.Filter(must=conditions)),
        wait=True,
    )
