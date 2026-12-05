"""Indexador del **catálogo semántico** de campos en Qdrant (T6.2, Fase 6).

Es el job que llena la colección `catalogo_campos` con la que `buscar_campo` resuelve por
significado cuando la búsqueda difusa no reconoce lo que dice el usuario. Se ejecuta **a mano** (o
desde un cron) cuando cambian etiquetas, grupos, valores de lista o se añade un formulario:

```
python -m poetry run python -m scripts.indexar_catalogo            # los del usuario
python -m poetry run python -m scripts.indexar_catalogo --cod-form 1092
python -m poetry run python -m scripts.indexar_catalogo --listar   # ver el índice
```

Notas de diseño:

- **Es incremental:** solo se embeben los campos cuyo texto cambió (se compara el `hash` guardado
  en el payload) y se borran los que ya no existen. Reindexar un formulario sin cambios es una
  lectura de Qdrant y nada más.
- **Con qué usuario se indexa:** con uno que vea el catálogo completo del formulario. El índice es
  del formulario, no de la persona; la visibilidad se aplica **al buscar** (cada candidato se
  valida contra los campos que ese usuario ve, `catalog/semantic.py`). Por defecto se usa
  `DEV_USERNAME` del `.env`.
- **Qué se indexa:** metadatos del campo (etiqueta, nombre técnico, sección, tipo y valores de sus
  listas). Nunca valores de registros de negocio (D14).
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Sequence

from app.catalog import semantic, service
from app.config import get_settings
from app.core.consola import preparar_consola
from app.llm.embeddings import ClienteDeEmbeddings
from app.vector import catalogo as indice


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Argumentos de línea de comandos."""
    parser = argparse.ArgumentParser(description="Indexa el catálogo de campos en Qdrant.")
    parser.add_argument(
        "--username",
        default=None,
        help="Usuario con el que se lee el catálogo (por defecto, DEV_USERNAME del .env)",
    )
    parser.add_argument(
        "--cod-form",
        dest="cod_forms",
        type=int,
        action="append",
        default=None,
        help="Formulario a indexar (se puede repetir). Por defecto, todos los del usuario.",
    )
    parser.add_argument(
        "--listar", action="store_true", help="Muestra el estado del índice y no indexa nada"
    )
    parser.add_argument(
        "--limpiar",
        action="store_true",
        help="Borra los campos de los formularios indicados antes de indexar",
    )
    return parser.parse_args(argv)


def _formularios(username: str, cod_forms: Sequence[int] | None) -> list[service.FormularioInfo]:
    """Formularios a indexar, validados contra los que el usuario tiene habilitados."""
    habilitados = service.formularios_habilitados_cache(username)
    if cod_forms is None:
        return list(habilitados)
    pedidos = set(cod_forms)
    return [formulario for formulario in habilitados if formulario.cod_form in pedidos]


async def run(argv: Sequence[str] | None = None) -> int:
    """Indexa el catálogo y devuelve el código de salida."""
    preparar_consola()
    args = parse_args(argv)
    settings = get_settings()
    username = args.username or settings.dev_username

    print(f"QDRANT_URL={settings.qdrant_url}  VECTOR_ENABLED={settings.vector_enabled}")
    print(f"usuario de indexado: {username}")

    if not settings.vector_enabled or not settings.catalog_semantic_enabled:
        print("El catálogo semántico está desactivado (VECTOR_ENABLED / CATALOG_SEMANTIC_ENABLED).")
        return 1

    formularios = _formularios(username, args.cod_forms)
    if not formularios:
        print("No hay formularios que indexar para ese usuario (o los códigos no son suyos).")
        return 1

    if args.listar:
        try:
            total = await indice.contar()
        except Exception as exc:
            print(f"ERROR al consultar el índice: {type(exc).__name__}: {exc}")
            return 1
        for formulario in formularios:
            indexados = await indice.puntos_indexados(formulario.cod_form)
            print(f"  {formulario.cod_form} {formulario.nombre}: {len(indexados)} campo(s)")
        print(f"total en '{indice.COLECCION_CATALOGO}': {total} punto(s)")
        return 0

    embeddings = ClienteDeEmbeddings(settings)
    if not embeddings.configurado:
        print("OPENAI_API_KEY no configurada: no se pueden calcular los embeddings.")
        return 1

    fallos = 0
    for formulario in formularios:
        if args.limpiar:
            await indice.borrar(formulario.cod_form)
        resultado = await semantic.indexar_formulario(
            formulario.cod_form,
            username,
            embeddings=embeddings,
            settings=settings,
        )
        estado = "ok" if resultado.ok else "ERROR"
        print(
            f"  [{estado}] {formulario.cod_form} {formulario.nombre}: "
            f"{resultado.indexados} indexado(s), {resultado.sin_cambios} sin cambios, "
            f"{resultado.borrados} borrado(s), {resultado.segundos}s"
        )
        for error in resultado.errores:
            print(f"          {error}")
        fallos += 0 if resultado.ok else 1

    await embeddings.cerrar()
    total = await indice.contar()
    print(f"total en '{indice.COLECCION_CATALOGO}': {total} punto(s)")
    return 1 if fallos else 0


def main(argv: Sequence[str] | None = None) -> int:
    """Punto de entrada del módulo."""
    return asyncio.run(run(argv))


if __name__ == "__main__":  # pragma: no cover - uso manual
    raise SystemExit(main())
