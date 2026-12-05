"""Catálogo semántico de campos: indexado y búsqueda por similitud (Fase 6, T6.1–T6.3).

La búsqueda difusa (`catalog/service.buscar_campo`) compara **palabras**: funciona muy bien cuando
el usuario dice un trozo de la etiqueta («monto bruto») y mal cuando la dice con sus propias
palabras («¿cuánto pagamos de detracción?» frente a la etiqueta *Detracción / Retención (%)*).
Aquí se compara **significado**: el campo se convierte en un texto (etiqueta, nombre técnico,
sección y valores de lista), se embebe y se guarda en Qdrant.

Tres reglas que no se negocian:

1. **Nunca se embeben valores de registros.** El texto de un campo es metadato del formulario
   (`NombreCampo`, `EtiquetaCampo`, `Grupo`, `TipoDato` y los valores de sus listas), jamás el
   contenido de una fila de un registro (D14, `docs/04_SEGURIDAD.md`).
2. **El índice no amplía el alcance.** La búsqueda solo mira los formularios habilitados del
   usuario y, además, **valida cada candidato contra los campos que ese usuario ve de verdad**
   (`campos_de_formulario`). Si el índice devolviera un campo que el usuario no puede consultar
   —porque el catálogo se construyó con otro usuario o está desactualizado—, se descarta y se
   registra el aviso: el índice puede **reordenar** y **cubrir huecos** entre campos visibles,
   pero no puede añadir ninguno (`docs/04_SEGURIDAD.md §3`).
3. **Es una mejora, no un requisito.** Sin `OPENAI_API_KEY`, sin Qdrant o con el índice vacío, el
   bot sigue resolviendo campos con la búsqueda difusa de siempre; el fallo se registra y se
   sigue. Por eso la tool degrada en silencio y nunca propaga un error de índice al LLM.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from time import perf_counter
from typing import Any, Protocol

import structlog
from sqlalchemy import Engine

from app.catalog import service
from app.catalog.service import CoincidenciaCampo
from app.config import Settings, get_settings
from app.core.errors import ErrorDependencia
from app.db.detalle_repo import CampoCatalogo, ValorDeLista
from app.vector import catalogo as indice

_registro = structlog.get_logger("app.catalog.semantic")

#: Texto con el que se identifica un campo sin sección: el grupo viene vacío en algunos campos.
SIN_SECCION = "sin sección"


class Embeddings(Protocol):
    """Lo que se necesita del cliente de embeddings (permite inyectar un doble en las pruebas)."""

    async def embeber(self, textos: Sequence[str]) -> list[list[float]]: ...

    async def embeber_uno(self, texto: str) -> list[float] | None: ...


# --------------------------------------------------------------------------- texto del campo


def texto_del_campo(campo: CampoCatalogo, valores: Sequence[ValorDeLista] = ()) -> str:
    """Texto que representa un campo para el índice semántico.

    Se escribe en lenguaje natural a propósito: es lo que compara el modelo de embeddings, y una
    frase («admite los valores X, Y») se parece más a como pregunta una persona que una lista de
    campos separados por comas.

    Los **valores de lista** forman parte del texto porque son la forma más habitual de nombrar un
    campo sin citarlo: «dólares» debe encontrar *Moneda*, y «NO CUMPLE» el resultado del checklist.
    """
    partes = [f'Campo "{campo.etiqueta}" (nombre técnico {campo.nombre_campo})']
    if campo.grupo:
        partes.append(f'de la sección "{campo.grupo}"')
    if valores:
        mostrados = [valor.mostrado for valor in valores if valor.mostrado]
        if mostrados:
            partes.append(f"Admite los valores: {', '.join(mostrados[:40])}")
    return ". ".join(partes) + "."


def score_desde_similitud(similitud: float) -> float:
    """Convierte la similitud de Qdrant (coseno) a la escala de `buscar_campo` (0–100).

    Se mantiene la misma escala que la búsqueda difusa para que un candidato semántico y uno
    difuso puedan compararse y ordenarse juntos (`catalog/service.py`).
    """
    return max(0.0, min(1.0, float(similitud))) * 100.0


# --------------------------------------------------------------------------- indexado


@dataclass(slots=True)
class ResultadoDeIndexado:
    """Qué hizo el indexador con un formulario (para registrarlo y probarlo)."""

    cod_form: int
    campos: int = 0
    indexados: int = 0
    sin_cambios: int = 0
    borrados: int = 0
    segundos: float = 0.0
    errores: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """¿Terminó sin errores?"""
        return not self.errores


def _datos_de_campos(
    cod_form: int, username: str, *, engine: Engine | None
) -> list[tuple[CampoCatalogo, tuple[ValorDeLista, ...]]]:
    """Campos del formulario con los valores de su lista (los que se van a embeber)."""
    datos: list[tuple[CampoCatalogo, tuple[ValorDeLista, ...]]] = []
    for campo in service.campos_de_formulario(cod_form, username, engine=engine):
        valores: tuple[ValorDeLista, ...] = ()
        if campo.tiene_lista:
            valores = tuple(
                service.valores_de_lista_de_campo(
                    cod_form, username, campo.nombre_campo, engine=engine
                )
            )
        datos.append((campo, valores))
    return datos


async def indexar_formulario(
    cod_form: int,
    username: str,
    *,
    embeddings: Embeddings | None = None,
    cliente: Any | None = None,
    settings: Settings | None = None,
    engine: Engine | None = None,
) -> ResultadoDeIndexado:
    """Indexa (o reindexa) los campos de un formulario. **Nunca lanza.**

    Es incremental: solo se embeben los campos cuyo texto cambió respecto al `hash` guardado en el
    índice, y se borran los que ya no existen en el catálogo. Así, reindexar tras un cambio de
    etiquetas cuesta lo justo y no depende de tener que vaciar la colección.

    `username` es el usuario con el que se **lee** el catálogo (hace falta uno con acceso; el
    índice es del formulario, no del usuario) y se documenta que el índice se construye con un
    usuario amplio: la visibilidad se aplica siempre al buscar, no aquí.
    """
    configuracion = settings or get_settings()
    resultado = ResultadoDeIndexado(cod_form=cod_form)
    inicio = perf_counter()

    if not configuracion.catalog_semantic_enabled:
        resultado.errores.append("catalogo semántico desactivado (CATALOG_SEMANTIC_ENABLED=false)")
        return resultado

    try:
        datos = _datos_de_campos(cod_form, username, engine=engine)
    except Exception as exc:
        resultado.errores.append(f"catálogo no disponible: {type(exc).__name__}")
        return resultado

    resultado.campos = len(datos)
    if not datos:
        resultado.errores.append(
            f"el usuario {username} no ve campos del formulario {cod_form} (sin registros "
            "accesibles o formulario inexistente)"
        )
        return resultado

    existentes = await indice.puntos_indexados(cod_form, cliente)
    textos = {campo.nombre_campo: texto_del_campo(campo, valores) for campo, valores in datos}
    pendientes = [
        (campo, valores)
        for campo, valores in datos
        if existentes.get(campo.nombre_campo) != indice.hash_de_texto(textos[campo.nombre_campo])
    ]
    resultado.sin_cambios = len(datos) - len(pendientes)

    try:
        if pendientes:
            resultado.indexados = await _subir_pendientes(
                cod_form, pendientes, textos, configuracion, embeddings, cliente
            )
        sobrantes = [nombre for nombre in existentes if nombre and nombre not in textos]
        if sobrantes:
            await indice.borrar(cod_form, nombres=sobrantes, cliente=cliente)
            resultado.borrados = len(sobrantes)
    except ErrorDependencia as exc:
        resultado.errores.append(str(exc))
    except Exception as exc:  # pragma: no cover - salvaguarda: el índice nunca tumba un job
        resultado.errores.append(f"fallo inesperado: {type(exc).__name__}")

    resultado.segundos = round(perf_counter() - inicio, 3)
    if resultado.ok:
        _registro.info(
            "catalogo_indexado",
            cod_form=cod_form,
            campos=resultado.campos,
            indexados=resultado.indexados,
            sin_cambios=resultado.sin_cambios,
            borrados=resultado.borrados,
            segundos=resultado.segundos,
        )
    return resultado


async def _subir_pendientes(
    cod_form: int,
    pendientes: Sequence[tuple[CampoCatalogo, tuple[ValorDeLista, ...]]],
    textos: dict[str, str],
    settings: Settings,
    embeddings: Embeddings | None,
    cliente: Any | None,
) -> int:
    """Embebe y sube los campos que cambiaron (en lotes, para no hacer 70 llamadas)."""
    if embeddings is None:
        raise ErrorDependencia("Los embeddings no están configurados (falta OPENAI_API_KEY).")

    lote = max(1, int(settings.catalog_semantic_batch))
    subidos = 0
    for inicio in range(0, len(pendientes), lote):
        trozo = pendientes[inicio : inicio + lote]
        vectores = await embeddings.embeber([textos[campo.nombre_campo] for campo, _ in trozo])
        if len(vectores) != len(trozo):
            raise ErrorDependencia("El modelo devolvió menos vectores que textos enviados.")
        subidos += await indice.guardar(
            [
                indice.PuntoDeCampo(
                    vector=vector,
                    cod_form=cod_form,
                    nombre_campo=campo.nombre_campo,
                    etiqueta=campo.etiqueta,
                    grupo=campo.grupo,
                    tipo_dato=campo.tipo_dato,
                    texto=textos[campo.nombre_campo],
                )
                for vector, (campo, _) in zip(vectores, trozo, strict=True)
            ],
            cliente=cliente,
        )
    return subidos


# --------------------------------------------------------------------------- búsqueda


def _valores_del_campo(
    campo: CampoCatalogo, cod_form: int, username: str, *, engine: Engine | None
) -> tuple[ValorDeLista, ...]:
    """Valores de la lista del campo (los mismos que devuelve la búsqueda difusa)."""
    if not campo.tiene_lista:
        return ()
    return tuple(
        service.valores_de_lista_de_campo(cod_form, username, campo.nombre_campo, engine=engine)
    )


async def buscar_semantico(
    username: str,
    texto: str,
    *,
    cod_forms: Sequence[int],
    embeddings: Embeddings | None = None,
    cliente: Any | None = None,
    settings: Settings | None = None,
    engine: Engine | None = None,
    limite: int | None = None,
) -> list[CoincidenciaCampo]:
    """Campos más parecidos **en significado**, siempre dentro de lo que el usuario puede ver.

    `cod_forms` sale del JWT (`UserContext.formularios`) o de la conversación; nunca del texto del
    LLM. Devuelve `[]` (sin ruido y sin excepción) cuando no hay embeddings, no hay índice o nada
    supera el umbral: es una mejora de la resolución de campos, no un requisito para responder.
    """
    consulta = (texto or "").strip()
    if not consulta or not cod_forms:
        return []

    configuracion = settings or get_settings()
    if not configuracion.catalog_semantic_enabled or embeddings is None:
        return []

    vector = await embeddings.embeber_uno(consulta)
    if vector is None:
        return []

    try:
        encontrados = await indice.buscar(
            vector,
            cod_forms,
            limite=limite or int(configuracion.catalog_semantic_top_k),
            min_score=float(configuracion.catalog_semantic_min_score),
            cliente=cliente,
        )
    except ErrorDependencia as exc:
        _registro.warning("catalogo_semantico_no_disponible", detalle=str(exc)[:160])
        return []

    return _validar_visibilidad(username, encontrados, engine=engine)


def _validar_visibilidad(
    username: str, encontrados: Sequence[indice.ResultadoDeBusqueda], *, engine: Engine | None
) -> list[CoincidenciaCampo]:
    """Convierte lo encontrado en candidatos **solo si el usuario ve ese campo de verdad**.

    Esta es la barrera que hace que el índice no pueda ampliar el alcance: el catálogo del
    formulario se vuelve a leer para **ese** usuario y lo que no esté allí se descarta.
    """
    campos_por_formulario: dict[int, dict[str, CampoCatalogo]] = {}
    candidatos: list[CoincidenciaCampo] = []
    for hallado in encontrados:
        if hallado.cod_form not in campos_por_formulario:
            campos_por_formulario[hallado.cod_form] = {
                campo.nombre_campo: campo
                for campo in service.campos_de_formulario(hallado.cod_form, username, engine=engine)
            }
        campo = campos_por_formulario[hallado.cod_form].get(hallado.nombre_campo)
        if campo is None:
            # No es un error del usuario: o el índice está desactualizado o su catálogo es más
            # pequeño (usuario con menos registros visibles). Nunca se le muestra el campo.
            _registro.warning(
                "catalogo_semantico_descartado",
                cod_form=hallado.cod_form,
                campo=hallado.nombre_campo,
                motivo="no visible para el usuario",
            )
            continue
        candidatos.append(
            CoincidenciaCampo(
                campo=campo,
                score=score_desde_similitud(hallado.score),
                valores_lista=_valores_del_campo(campo, hallado.cod_form, username, engine=engine),
            )
        )
    return candidatos


def disponible(
    *,
    cod_forms: Sequence[int],
    embeddings: Embeddings | None,
    cliente: Any | None = None,
    settings: Settings | None = None,
) -> bool:
    """¿Tiene sentido intentar la búsqueda semántica? (barato: no consulta Qdrant)."""
    configuracion = settings or get_settings()
    return bool(
        configuracion.catalog_semantic_enabled
        and configuracion.vector_enabled
        and embeddings is not None
        and cliente is not None
        and cod_forms
    )
