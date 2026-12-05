"""Logging estructurado y redacción de secretos: `/health` y `/ready` (T4.4).

- **`/health`** (liveness, público): el proceso está vivo. No consulta nada externo: si lo hiciera,
  un orquestador reiniciaría el contenedor por un fallo que no es del proceso.
- **`/ready`** (readiness): ¿puede el bot atender una pregunta **ahora**? Comprueba lo que de
  verdad hace falta para responder: SQL Server (los datos), PostgreSQL (sesiones y auditoría) y el
  modelo configurado. Qdrant y los embeddings son **opcionales**: sin ellos el bot responde igual
  con el índice trigram (D14), así que se informan pero no bloquean.
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Response
from sqlalchemy import text

from app.api.deps import DependeDeContexto, DependeDeSesionPg
from app.config import get_settings
from app.db.mssql import get_engine
from app.db.pg import pg_disponible

router = APIRouter(tags=["infra"])

TIMEOUT_CHECK = 3.0


def _sqlserver_responde() -> bool:
    """¿SQL Server contesta? (una consulta trivial, en el *threadpool* de FastAPI)."""
    try:
        with get_engine().connect() as conexion:
            conexion.execute(text("SELECT 1")).scalar()
    except Exception:  # pragma: no cover - depende del entorno
        return False
    return True


@router.get("/health", summary="Liveness")
async def health() -> dict[str, str]:
    """El proceso está vivo (no comprueba dependencias)."""
    settings = get_settings()
    return {"status": "ok", "env": settings.env}


@router.get("/ready", summary="Readiness")
async def ready(
    response: Response,
    sesion: DependeDeSesionPg,
    contexto: DependeDeContexto,
) -> dict[str, object]:
    """¿Se puede atender una consulta? Devuelve 503 si falta algo imprescindible.

    Se comprueba también que el usuario del token tenga acceso al bot: un `/ready` que dijera
    «listo» a quien no puede usar el asistente no serviría de nada.
    """
    settings = get_settings()
    sqlserver = await asyncio.to_thread(_sqlserver_responde)
    postgres = await pg_disponible()
    llm = bool(
        settings.azure_openai_endpoint
        and settings.azure_openai_api_key.get_secret_value()
        and settings.azure_openai_deployment_name
    )

    from app.agent.prompts import bloque_normativo_disponible
    from app.llm.embeddings import ClienteDeEmbeddings
    from app.vector import catalogo as indice_catalogo
    from app.vector import qdrant as indice

    embeddings = ClienteDeEmbeddings(settings).configurado
    # El índice vectorial es opcional: si no responde, la memoria funciona con `pg_trgm` (D14).
    vectorial = await indice.disponible() if settings.vector_enabled else False
    # El catálogo semántico de campos (Fase 6) también es opcional: sin índice, `buscar_campo`
    # resuelve con la búsqueda difusa. Se informa de cuántos campos hay indexados porque un
    # índice vacío es un síntoma silencioso: todo «funciona», solo que por significado no
    # encuentra nada (y eso el usuario lo nota como «no entiende lo que digo»).
    catalogo_semantico = 0
    if settings.catalog_semantic_enabled and vectorial:
        try:
            catalogo_semantico = await asyncio.wait_for(indice_catalogo.contar(), TIMEOUT_CHECK)
        except Exception:  # pragma: no cover - depende del entorno
            catalogo_semantico = 0
    # El prompt se construye con el bloque normativo de `docs/09_DICCIONARIO_DATOS.md`, que tiene
    # que estar **dentro de la imagen**: si falta, el chat no puede responder ni una pregunta.
    prompt = bloque_normativo_disponible()

    obligatorios = {
        "sqlserver": sqlserver,
        "postgres": postgres,
        "llm": llm,
        "prompt": prompt,
    }
    listo = all(obligatorios.values())
    if not listo:
        response.status_code = 503

    return {
        "status": "ok" if listo else "no_disponible",
        "env": settings.env,
        "usuario": contexto.username,
        "checks": {
            **obligatorios,
            "embeddings": embeddings,
            "qdrant": vectorial,
            "memoria_vectorial": bool(vectorial and embeddings),
            "catalogo_semantico": catalogo_semantico,
        },
        "degradado": not (vectorial and embeddings),
    }
