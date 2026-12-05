"""Índice vectorial del **catálogo de campos** (T6.1/T6.2, Fase 6).

Qué guarda: un punto por **campo** de un formulario, con el texto con el que se identifica
(etiqueta, nombre técnico, grupo y valores de lista). Sirve para lo que la búsqueda difusa no
alcanza: cuando el usuario nombra un campo con *sus* palabras («¿cuánto pagamos de detracción?»)
en lugar de con un fragmento de la etiqueta.

Qué **no** guarda: valores de registros. El catálogo es metadato del formulario
(`NombreCampo`, `EtiquetaCampo`, `Grupo`, `TipoDato` y los valores de sus listas), nunca filas de
`UFN_FORMITEM`/`UFN_FORMITEM_DETALLE` de un registro concreto (D14 y `docs/04_SEGURIDAD.md`).

Seguridad: la colección es **compartida** (no hay una colección por usuario) y este módulo nunca
decide qué puede ver alguien; el filtro de `cod_form` se recibe ya resuelto y quien busca valida
además cada candidato contra los campos visibles del usuario (`catalog/semantic.py`). Aun así,
**toda** consulta se construye con el filtro de formularios: no existe una búsqueda «global».

Detalle de diseño (D57): el identificador de cada punto es **determinista**
(`uuid5(cod_form:campo)`), así que reindexar es un `upsert` idempotente y el modo incremental solo
necesita comparar el `hash` del texto para saber qué cambió.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

import structlog
from qdrant_client import AsyncQdrantClient, models

from app.config import Settings, get_settings
from app.core.errors import ErrorDependencia

_registro = structlog.get_logger("app.vector.catalogo")

#: Colección del catálogo semántico de campos (una sola para todos los formularios).
COLECCION_CATALOGO = "catalogo_campos"

#: Espacio de nombres para generar identificadores deterministas (no cambiar: obligaría a
#: reindexar todo).
ESPACIO = uuid.UUID("6f8a1b3c-2d4e-4f50-9a1b-7c2d3e4f5a60")


def id_de_campo(cod_form: int, nombre_campo: str) -> uuid.UUID:
    """Identificador estable de un campo dentro de su formulario."""
    return uuid.uuid5(ESPACIO, f"{int(cod_form)}:{nombre_campo.strip().upper()}")


def hash_de_texto(texto: str) -> str:
    """Huella del texto indexado: es lo que decide si un campo hay que volver a embeber.

    Se guarda en el payload para poder comparar sin volver a llamar al modelo de embeddings.
    """
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True, slots=True)
class PuntoDeCampo:
    """Campo del catálogo listo para subir al índice."""

    vector: list[float]
    cod_form: int
    nombre_campo: str
    etiqueta: str
    grupo: str | None = None
    tipo_dato: str | None = None
    texto: str = ""
    punto_id: uuid.UUID | None = None

    @property
    def id(self) -> uuid.UUID:
        """Identificador determinista del punto."""
        return self.punto_id or id_de_campo(self.cod_form, self.nombre_campo)

    def payload(self) -> dict[str, Any]:
        """Payload del punto: metadatos del campo, nunca valores de registros."""
        return {
            "cod_form": int(self.cod_form),
            "nombre_campo": self.nombre_campo,
            "etiqueta": self.etiqueta,
            "grupo": self.grupo or "",
            "tipo_dato": self.tipo_dato or "",
            "texto": self.texto,
            "hash": hash_de_texto(self.texto),
        }


def filtro_de_formularios(cod_forms: Iterable[int]) -> models.Filter:
    """Filtro **obligatorio** de toda búsqueda del catálogo.

    Con la lista vacía se devuelve un filtro imposible a propósito: es preferible no encontrar
    nada a encontrar campos de formularios que el usuario no tiene habilitados.
    """
    permitidos = sorted({int(cod_form) for cod_form in cod_forms})
    return models.Filter(
        must=[models.FieldCondition(key="cod_form", match=models.MatchAny(any=list(permitidos)))]
    )


async def asegurar_coleccion(
    cliente: AsyncQdrantClient | None = None, *, dimension: int | None = None
) -> None:
    """Crea la colección del catálogo si no existe (y comprueba su dimensión)."""
    from app.vector import qdrant

    await qdrant.asegurar_coleccion(cliente, dimension=dimension, coleccion=COLECCION_CATALOGO)


async def puntos_indexados(
    cod_form: int, cliente: AsyncQdrantClient | None = None
) -> dict[str, str]:
    """`{nombre_campo: hash}` de lo que hay indexado de ese formulario.

    Es la base del modo incremental: comparar con lo que el catálogo dice **ahora** permite subir
    solo lo que cambió y borrar lo que ya no existe.
    """
    api = cliente or _cliente()
    if not await api.collection_exists(COLECCION_CATALOGO):
        return {}

    existentes: dict[str, str] = {}
    desplazamiento: Any = None
    while True:
        lote, desplazamiento = await api.scroll(
            collection_name=COLECCION_CATALOGO,
            scroll_filter=filtro_de_formularios([cod_form]),
            limit=256,
            offset=desplazamiento,
            with_payload=True,
            with_vectors=False,
        )
        for punto in lote:
            datos = punto.payload or {}
            existentes[str(datos.get("nombre_campo") or "")] = str(datos.get("hash") or "")
        if desplazamiento is None:
            break
    return existentes


async def guardar(puntos: Sequence[PuntoDeCampo], cliente: AsyncQdrantClient | None = None) -> int:
    """Sube (o reemplaza) puntos del catálogo. Devuelve cuántos se guardaron."""
    if not puntos:
        return 0
    api = cliente or _cliente()
    await asegurar_coleccion(api, dimension=len(puntos[0].vector))
    await api.upsert(
        collection_name=COLECCION_CATALOGO,
        points=[
            models.PointStruct(id=str(punto.id), vector=punto.vector, payload=punto.payload())
            for punto in puntos
        ],
        wait=True,
    )
    return len(puntos)


async def borrar(
    cod_form: int,
    *,
    nombres: Sequence[str] | None = None,
    cliente: AsyncQdrantClient | None = None,
) -> None:
    """Borra los campos indicados del formulario (o todos si no se indican nombres)."""
    api = cliente or _cliente()
    if not await api.collection_exists(COLECCION_CATALOGO):
        return

    condiciones: list[models.Condition] = [
        models.FieldCondition(key="cod_form", match=models.MatchValue(value=int(cod_form)))
    ]
    if nombres:
        condiciones.append(
            models.FieldCondition(key="nombre_campo", match=models.MatchAny(any=list(nombres)))
        )
    await api.delete(
        collection_name=COLECCION_CATALOGO,
        points_selector=models.FilterSelector(filter=models.Filter(must=condiciones)),
        wait=True,
    )


@dataclass(slots=True)
class ResultadoDeBusqueda:
    """Un campo del catálogo con su similitud."""

    cod_form: int
    nombre_campo: str
    etiqueta: str
    grupo: str = ""
    tipo_dato: str = ""
    score: float = 0.0
    payload: dict[str, Any] = field(default_factory=dict)


async def buscar(
    vector: list[float],
    cod_forms: Iterable[int],
    *,
    limite: int = 8,
    min_score: float | None = None,
    cliente: AsyncQdrantClient | None = None,
) -> list[ResultadoDeBusqueda]:
    """Campos más parecidos, **solo** de los formularios indicados.

    `cod_forms` lo calcula el servidor a partir del JWT (`UserContext.formularios`), nunca el LLM
    ni el cuerpo de la petición.
    """
    permitidos = sorted({int(cod_form) for cod_form in cod_forms})
    if not permitidos:
        return []

    api = cliente or _cliente()
    if not await api.collection_exists(COLECCION_CATALOGO):
        return []

    configuracion = get_settings()
    umbral = min_score if min_score is not None else float(configuracion.catalog_semantic_min_score)
    try:
        resultado = await api.query_points(
            collection_name=COLECCION_CATALOGO,
            query=vector,
            limit=max(1, limite),
            query_filter=filtro_de_formularios(permitidos),
            score_threshold=umbral,
            with_payload=True,
        )
    except ErrorDependencia:
        raise
    except Exception as exc:  # el índice es una mejora: quien llama decide si seguir sin él
        _registro.warning("busqueda_catalogo_fallida", error=type(exc).__name__)
        raise ErrorDependencia("No se pudo consultar el índice del catálogo.") from exc

    encontrados: list[ResultadoDeBusqueda] = []
    for punto in resultado.points:
        datos = punto.payload or {}
        encontrados.append(
            ResultadoDeBusqueda(
                cod_form=int(datos.get("cod_form") or 0),
                nombre_campo=str(datos.get("nombre_campo") or ""),
                etiqueta=str(datos.get("etiqueta") or ""),
                grupo=str(datos.get("grupo") or ""),
                tipo_dato=str(datos.get("tipo_dato") or ""),
                score=float(punto.score or 0.0),
                payload=dict(datos),
            )
        )
    return encontrados


async def contar(cliente: AsyncQdrantClient | None = None) -> int:
    """Cuántos campos hay indexados (informativo para `/ready` y el diagnóstico)."""
    api = cliente or _cliente()
    if not await api.collection_exists(COLECCION_CATALOGO):
        return 0
    informacion = await api.get_collection(COLECCION_CATALOGO)
    return int(getattr(informacion, "points_count", 0) or 0)


def _cliente() -> AsyncQdrantClient:
    """Cliente de Qdrant compartido (se importa aquí para no crear ciclos)."""
    from app.vector import qdrant

    return qdrant.get_cliente(_settings())


def _settings() -> Settings:
    """Configuración del proceso (indirección para las pruebas)."""
    return get_settings()
