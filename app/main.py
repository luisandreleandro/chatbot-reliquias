"""Punto de entrada de la API FastAPI."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import structlog
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from app import __version__
from app.api.acceso import router as acceso_router
from app.api.admin import router as admin_router
from app.api.artifacts import router as artifacts_router
from app.api.chat import router as chat_router
from app.api.feedback import router as feedback_router
from app.api.health import router as health_router
from app.api.memoria import router as memoria_router
from app.artifacts.maintenance import ResumenDePurga, purgar_caducados
from app.catalog import prewarm
from app.config import Settings, get_settings
from app.core.errors import registrar_manejadores
from app.core.limites import registrar_cors, registrar_limites
from app.core.logging import configurar_logging
from app.core.middleware import registrar_middleware_de_traza
from app.db import contexto_repo
from app.db.pg import dispose_pg, sesion_de_pg
from app.llm import embeddings
from app.llm.client import cerrar_cliente as cerrar_llm
from app.llm.client import get_cliente
from app.llm.embeddings import cerrar_cliente as cerrar_embeddings
from app.memory import maintenance as mantenimiento_de_memoria
from app.memory.maintenance import ResultadoDeMantenimiento
from app.vector import qdrant as indice

DESCRIPTION = """Agente conversacional para consultar registros de formularios de FormuFácil.

Responde **solo** con datos del formulario solicitado, obtenidos mediante herramientas
parametrizadas de solo lectura sobre SQL Server. El modelo no escribe SQL y no calcula cifras.
"""


@asynccontextmanager
async def _lifespan(application: FastAPI) -> AsyncIterator[None]:
    """Recursos del proceso: precalienta el catálogo al arrancar y suelta todo al apagar.

    El precalentamiento se lanza **en segundo plano**: adelantar el catálogo mejora la latencia del
    primer turno, pero el servicio no puede quedarse sin aceptar peticiones mientras lo hace. El
    **mantenimiento** (T8.6) también, y por la misma razón: cerrar sesiones inactivas llama al
    modelo y purgar artefactos toca el disco.
    """
    settings = get_settings()
    _avisar_si_falta_el_prompt()
    tarea = asyncio.create_task(_trabajos_de_arranque(settings))
    mantenimiento = asyncio.create_task(_mantenimiento_periodico(settings))
    try:
        yield
    finally:
        tarea.cancel()
        mantenimiento.cancel()
        await cerrar_llm()
        await cerrar_embeddings()
        await indice.cerrar_cliente()
        await dispose_pg()


def _avisar_si_falta_el_prompt() -> None:
    """Grita en el arranque si el prompt del sistema no se puede construir.

    Sin esta comprobación, un despliegue al que le falte `docs/09_DICCIONARIO_DATOS.md` se ve sano
    (`/health` responde y `/ready` no construye el prompt) y falla en **cada** pregunta con un 500.
    Con el aviso, el problema se ve en el primer segundo y en los logs de arranque.
    """
    from app.agent.prompts import RUTA_DICCIONARIO, bloque_normativo_disponible

    if bloque_normativo_disponible():
        return
    structlog.get_logger("app.main").error(
        "bloque_normativo_ausente",
        ruta=str(RUTA_DICCIONARIO),
        detalle="el chat responderá 500 hasta que el documento esté disponible",
    )


async def _trabajos_de_arranque(settings: Settings) -> None:
    """Lo que se hace al arrancar sin retrasar la primera petición (nunca propaga errores).

    1. Avisar si el índice del catálogo semántico está vacío (mejora ausente, no fallo).
    2. Adelantar el catálogo de los usuarios conocidos (T4.6).
    3. Cargar en memoria el **contexto de negocio** de todos los formularios (T10.7).

    El punto 3 importa porque el vocabulario que resuelve «monto» → *Importe* ya **no está en
    código**: `buscar_campo` lo lee de la caché en proceso, así que cualquier llamada que no venga
    de un turno (scripts, pruebas, primeros segundos tras arrancar) se encontraría sin vocabulario.
    Es una tabla pequeña y el turno, además, lo refresca por formulario cuando toca.
    """
    try:
        await _avisar_si_el_indice_esta_vacio(settings)
        async with sesion_de_pg(settings) as sesion:
            await prewarm.precalentar(sesion, settings, limite=int(settings.prewarm_usuarios))
            await _cargar_contexto(sesion)
    except asyncio.CancelledError:  # pragma: no cover - apagado durante el precalentamiento
        raise
    except Exception as exc:  # arrancar no puede depender de la caché
        structlog.get_logger("app.main").warning(
            "precalentamiento_omitido", error=type(exc).__name__
        )


async def _mantenimiento_periodico(settings: Settings) -> None:
    """Mantenimiento en segundo plano mientras el servicio vive (T8.6).

    Espera **primero** y trabaja después: el arranque ya tiene sus propios trabajos y no conviene
    sumar carga en el primer segundo. Con `MAINTENANCE_MINUTES=0` se desactiva (útil en pruebas y
    en un entorno donde la limpieza la haga algo externo). Se cancela sola al apagar.
    """
    minutos = int(settings.maintenance_minutes)
    if minutos <= 0:
        structlog.get_logger("app.main").info("mantenimiento_desactivado")
        return
    while True:
        await asyncio.sleep(minutos * 60)
        await mantenimiento_una_vez(settings)


async def mantenimiento_una_vez(settings: Settings) -> None:
    """Una pasada de mantenimiento: sesiones inactivas y artefactos caducados (T8.6).

    **Dos cosas que no ocurrían solas y sí estaban prometidas:** las conversaciones inactivas nunca
    se cerraban —y con el cierre se pierden el resumen y las preferencias que alimentan la memoria
    de largo plazo, así que solo funcionaba `recordar`— y los artefactos caducados se acumulaban en
    el volumen.

    Las dos tareas van por separado, con su propia sesión: un fallo del modelo al resumir no puede
    dejar sin limpiar el disco (y al revés). Nada de esto puede tumbar el bot, y tampoco callarse:
    lo que falla queda en el log.
    """
    registro = structlog.get_logger("app.main")
    resultado = await _cerrar_sesiones_inactivas(settings, registro)
    purga = await _purgar_artefactos(settings, registro)

    if resultado.cerradas or purga.archivos or purga.pendientes:
        registro.info(
            "mantenimiento_hecho",
            sesiones=resultado.cerradas,
            entradas=resultado.entradas,
            artefactos=purga.archivos,
            pendientes=len(purga.pendientes),
        )


async def _cerrar_sesiones_inactivas(settings: Settings, registro: Any) -> ResultadoDeMantenimiento:
    """Cierra lo inactivo pasando lo aprendido a la memoria de largo plazo (T4.2c)."""
    try:
        cliente = get_cliente(settings)
        async with sesion_de_pg(settings) as sesion:
            return await mantenimiento_de_memoria.cerrar_sesiones_inactivas(
                sesion,
                settings,
                cliente=cliente if cliente.configurado else None,
                embeddings=embeddings.get_cliente(settings),
                vector=indice.get_cliente(settings) if settings.vector_enabled else None,
            )
    except asyncio.CancelledError:  # pragma: no cover - apagado a mitad del mantenimiento
        raise
    except Exception as exc:  # el mantenimiento no es crítico, pero no puede ser silencioso
        registro.warning("mantenimiento_memoria_fallido", error=type(exc).__name__)
        return ResultadoDeMantenimiento()


async def _purgar_artefactos(settings: Settings, registro: Any) -> ResumenDePurga:
    """Borra los artefactos caducados del volumen (T8.6)."""
    try:
        async with sesion_de_pg(settings) as sesion:
            return await purgar_caducados(sesion, settings)
    except asyncio.CancelledError:  # pragma: no cover - apagado a mitad del mantenimiento
        raise
    except Exception as exc:
        registro.warning("mantenimiento_artefactos_fallido", error=type(exc).__name__)
        return ResumenDePurga()


async def _cargar_contexto(sesion: AsyncSession) -> None:
    """Deja en la caché el contexto de negocio de todos los formularios que lo tengan (T10.7)."""
    formularios = await contexto_repo.refrescar(sesion)
    registro = structlog.get_logger("app.main")
    if formularios:
        registro.info("contexto_de_formularios_cargado", formularios=formularios)
        return
    # Cero es una señal operativa, no un detalle: sin contexto, `buscar_campo` solo resuelve con el
    # catálogo y se pierde el vocabulario de negocio. En un entorno nuevo se arregla aplicando
    # `migrations/sql/03_actualizar_contexto_formulario.sql`.
    registro.warning(
        "contexto_de_formularios_vacio",
        detalle=(
            "ningún formulario tiene contexto cargado: la búsqueda de campos no tendrá "
            "vocabulario de negocio. Revisa migrations/sql/03_actualizar_contexto_formulario.sql"
        ),
    )


async def _avisar_si_el_indice_esta_vacio(settings: Settings) -> None:
    """Avisa si el catálogo semántico está activo pero **no tiene ni un campo indexado**.

    Es un fallo silencioso por naturaleza (Fase 6): `buscar_campo` sigue resolviendo con la
    búsqueda difusa, así que el bot funciona y solo se nota en que «no entiende» según qué
    preguntas. La comprobación es **de mejor esfuerzo** y nunca impide levantar el servicio.
    """
    if not (settings.vector_enabled and settings.catalog_semantic_enabled):
        return
    from app.vector import catalogo as indice_catalogo

    try:
        puntos = await asyncio.wait_for(indice_catalogo.contar(), timeout=3.0)
    except Exception:  # pragma: no cover - depende del entorno
        return
    if puntos == 0:
        structlog.get_logger("app.main").warning(
            "catalogo_semantico_vacio",
            detalle=(
                "no hay campos indexados: `buscar_campo` resolverá solo con la búsqueda difusa. "
                "Ejecuta `python -m scripts.indexar_catalogo`."
            ),
        )


def create_app() -> FastAPI:
    """Construye la aplicación FastAPI."""
    settings = get_settings()
    configurar_logging(settings)

    application = FastAPI(
        title="FormuFácil Chatbot API",
        description=DESCRIPTION,
        version=__version__,
        docs_url="/docs" if settings.is_dev else None,
        redoc_url=None,
        lifespan=_lifespan,
    )

    registrar_manejadores(application)
    registrar_middleware_de_traza(application)
    registrar_limites(application, settings)
    application.include_router(health_router)
    application.include_router(acceso_router)
    application.include_router(chat_router)
    application.include_router(memoria_router)
    application.include_router(artifacts_router)
    application.include_router(feedback_router)
    application.include_router(admin_router)
    # El CORS se registra al final para quedar en la capa más externa: así las respuestas de
    # error (401, 429, 413) también llevan sus cabeceras y el navegador puede leerlas.
    registrar_cors(application, settings)

    return application


app = create_app()
