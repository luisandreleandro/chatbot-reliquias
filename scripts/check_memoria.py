"""Diagnóstico rápido de la memoria vectorial (uso manual, no forma parte de la suite).

Comprueba contra el Qdrant real: qué colecciones hay, si la de memoria existe con la dimensión
correcta y si una búsqueda responde. Con `--prueba-escritura` hace además un ciclo completo
**escribir → buscar → borrar** con embeddings reales sobre un usuario de diagnóstico: es la única
forma de saber que la memoria semántica funciona de verdad, porque cuando falla el bot sigue
respondiendo (cae al índice trigram) y el problema pasa desapercibido.

Uso:  python -m poetry run python -m scripts.check_memoria [--prueba-escritura]
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Sequence

from qdrant_client import AsyncQdrantClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.db.pg import sesion_de_pg
from app.llm.embeddings import ClienteDeEmbeddings
from app.memory.long_term import MemoriaDeUsuario
from app.vector import qdrant as indice

#: Usuario sintético: el diagnóstico nunca escribe memoria de una persona real.
USUARIO_DIAGNOSTICO = "diagnostico@dominio.pe"
TEXTO = "Prefiere las fechas de registro y trabaja con contratistas de Lima"
CONSULTA = "¿con qué contratistas trabajo?"


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Argumentos de línea de comandos."""
    parser = argparse.ArgumentParser(description="Diagnóstico de la memoria vectorial.")
    parser.add_argument(
        "--prueba-escritura",
        action="store_true",
        help="Escribe, busca y borra una memoria de prueba usando embeddings reales",
    )
    return parser.parse_args(argv)


async def comprobar_estructura(settings: Settings, api: AsyncQdrantClient) -> int:
    """Colección y búsqueda a bajo nivel (sin embeddings)."""
    try:
        colecciones = await api.get_collections()
        print(f"colecciones: {[c.name for c in colecciones.collections]}")
    except Exception as exc:
        print(f"ERROR al listar colecciones: {type(exc).__name__}: {exc}")
        return 1

    try:
        existe = await api.collection_exists(indice.COLECCION_MEMORIA)
        print(f"¿existe '{indice.COLECCION_MEMORIA}'?: {existe}")
    except Exception as exc:
        print(f"ERROR al comprobar la colección: {type(exc).__name__}: {exc}")
        return 1

    try:
        await indice.asegurar_coleccion(api, dimension=int(settings.embeddings_vector_size))
        print("colección asegurada (dimensión comprobada)")
    except Exception as exc:
        print(f"ERROR al asegurar la colección: {type(exc).__name__}: {exc}")
        return 1

    dimension = int(settings.embeddings_vector_size)
    try:
        puntos = await indice.buscar(f"ip:{USUARIO_DIAGNOSTICO}", [0.1] * dimension, cliente=api)
        print(f"búsqueda a bajo nivel OK: {len(puntos)} punto(s)")
    except Exception as exc:
        print(f"ERROR en la búsqueda: {type(exc).__name__}: {exc!r}"[:800])
        return 1
    return 0


async def comprobar_ciclo_completo(
    sesion: AsyncSession, settings: Settings, api: AsyncQdrantClient
) -> int:
    """Escribir → buscar → borrar con embeddings reales (lo que usa el bot)."""
    cliente = ClienteDeEmbeddings(settings)
    if not cliente.configurado:
        print("OPENAI_API_KEY no configurada: no se puede probar el ciclo completo")
        return 1

    memoria = MemoriaDeUsuario(
        sesion, settings, username=USUARIO_DIAGNOSTICO, embeddings=cliente, vector=api
    )
    entrada = await memoria.recordar(TEXTO, tipo="preferencia", origen="diagnostico")
    if entrada is None:
        print("ERROR: no se pudo guardar la memoria de prueba")
        return 1
    print(f"memoria escrita: {entrada.id}")

    encontradas = await memoria.recuperar(CONSULTA)
    textos = [e.texto for e in encontradas]
    print(f"recuperadas por la consulta «{CONSULTA}»: {textos}")

    borradas = await memoria.olvidar(ids=[entrada.id])
    print(f"memorias borradas al terminar: {borradas}")
    await cliente.cerrar()

    if TEXTO not in textos:
        print("ERROR: la memoria guardada no aparece en la búsqueda semántica")
        return 1
    if borradas != 1:
        print("ERROR: la memoria de prueba no se borró")
        return 1
    print("ciclo completo OK (escrito, encontrado por similitud y borrado en PG y Qdrant)")
    return 0


async def main(argv: Sequence[str] | None = None) -> int:
    """Comprueba la colección de memoria paso a paso."""
    args = parse_args(argv)
    settings = get_settings()
    print(f"QDRANT_URL={settings.qdrant_url}  VECTOR_ENABLED={settings.vector_enabled}")
    api = AsyncQdrantClient(url=settings.qdrant_url, timeout=10)

    try:
        codigo = await comprobar_estructura(settings, api)
        if codigo != 0 or not args.prueba_escritura:
            return codigo
        async with sesion_de_pg(settings) as sesion:
            return await comprobar_ciclo_completo(sesion, settings, api)
    finally:
        await api.close()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
