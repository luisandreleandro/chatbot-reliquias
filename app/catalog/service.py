"""Catálogo de formularios, campos y valores de lista (T1.3).

Responsabilidades:

1. **Formularios habilitados** para el usuario (`cUsaChatbot='1'`, `USUARIO.cActivo='1'`).
2. **Resolución del formulario**: por `cod_form`, por el prefijo del correlativo
   (`COM1` → 1092, ver D24) o por nombre.
3. **Campos** de cada formulario (etiqueta, tipo, grupo, si tiene lista) y sus **valores de
   lista** (código ↔ mostrado).
4. **Búsqueda difusa de campos**: el usuario pregunta por un fragmento de la etiqueta
   (`09_DICCIONARIO_DATOS.md §3.3`, RF-21) y, si no hay ninguna coincidencia de palabras, se
   reintenta con el **vocabulario del formulario cargado en la base de datos** (T10.7, antes el
   mapa en código `catalog/sinonimos.py`: «monto» → «importe»).

Todo se cachea con TTL (`CATALOG_TTL_SECONDS`) porque el catálogo cambia poco y las funciones
de SQL Server son costosas.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import structlog
from sqlalchemy import Engine

from app.catalog.contexto import (
    PUNTUACION_ANCLA,
    terminos_aplicables,
    variantes_del_vocabulario,
)
from app.catalog.normalize import (
    norm,
    norm_code,
    ordenar_por_coincidencia,
    puntuar_etiqueta,
    tokens_significativos,
)
from app.config import get_settings
from app.core.cache import TTLCache
from app.db import contexto_repo
from app.db.detalle_repo import CampoCatalogo, ValorDeLista, listar_campos, listar_valores_de_lista
from app.db.mssql import run_query

_registro = structlog.get_logger("app.catalog")

#: Cuánto vale una coincidencia con el **valor** de una lista frente a una con la etiqueta o el
#: nombre del campo (ver `buscar_campo`).
FACTOR_VALOR_LISTA = 0.95

#: Cuánto vale una coincidencia con el **grupo** del campo (ver `buscar_campo`).
FACTOR_GRUPO = 0.9

#: Margen de puntuación que se admite **por debajo del mejor candidato** cuando la búsqueda se
#: resolvió por el **vocabulario del formulario** (`buscar_campo`, T10.7; antes el mapa de código de
#: T9.5). Una coincidencia semántica no tiene por qué
#: arrastrar la cola que roza el umbral: sin este margen, «monto» devolvía también `PROVEEDOR`
#: con 80,8, y un candidato equivocado es peor que ninguno —el flujo, sin candidatos, pregunta o
#: dice que no lo encuentra; con uno malo, el agente responde con el campo equivocado—.
MARGEN_VOCABULARIO = 10.0

#: Cuántas palabras sueltas de la consulta se prueban en la última red (`_campos_por_partes`,
#: T9.12). Acotado a propósito: cada palabra recorre el catálogo del formulario.
MAX_PARTES = 4

#: Margen por debajo del mejor candidato que se conserva al unir los resultados por palabra.
MARGEN_PARTES = 12.0

FORMULARIOS_HABILITADOS = """
SELECT UF.eCodForm AS cod_form, F.cNombre AS nombre, F.cPrefijo AS prefijo
FROM dbo.USUARIOFORMULARIO UF
JOIN dbo.USUARIO U ON U.cUsername = UF.cUsername AND U.cActivo = '1'
JOIN dbo.FORMULARIO F ON F.eCodForm = UF.eCodForm
WHERE UF.cUsername = :username AND UF.cUsaChatbot = '1'
ORDER BY F.cNombre
"""

ESTADOS_DEL_FORMULARIO = """
SELECT Estado, COUNT(*) AS n
FROM dbo.UFN_FORMITEM(:cod_form, :username)
GROUP BY Estado
ORDER BY n DESC, Estado
"""

FORMULARIO_EXISTE = """
SELECT COUNT(*) AS n
FROM dbo.FORMULARIO
WHERE eCodForm = :cod_form AND cActivo = '1'
"""


@dataclass(frozen=True, slots=True)
class FormularioInfo:
    """Formulario consultable por el usuario."""

    cod_form: int
    nombre: str
    prefijo: str

    @classmethod
    def desde_fila(cls, fila: dict[str, Any]) -> FormularioInfo:
        return cls(
            cod_form=int(fila["cod_form"]),
            nombre=str(fila["nombre"] or ""),
            prefijo=str(fila["prefijo"] or ""),
        )

    def texto_busqueda(self) -> str:
        """Texto para comparar con lo que escribe el usuario."""
        return f"{self.nombre} {self.prefijo}"


@dataclass(frozen=True, slots=True)
class CoincidenciaCampo:
    """Campo del catálogo con su puntuación y, si aplica, los valores de su lista."""

    campo: CampoCatalogo
    score: float
    valores_lista: tuple[ValorDeLista, ...] = field(default=())

    @property
    def sugerencia(self) -> dict[str, Any]:
        """Representación para el LLM (y para pedir aclaración)."""
        return {
            "nombre_campo": self.campo.nombre_campo,
            "etiqueta": self.campo.etiqueta,
            "grupo": self.campo.grupo,
            "tipo": self.campo.tipo_dato,
            "tiene_lista": self.campo.tiene_lista,
            "valores_lista": [v.mostrado for v in self.valores_lista],
            "score": self.score,
        }


_cache: TTLCache[str, Any] = TTLCache(ttl_seconds=float(get_settings().catalog_ttl_seconds))


def limpiar_cache() -> None:
    """Invalida la caché del catálogo (pruebas, o tras un cambio de metadatos)."""
    _cache.invalidate()


def estadisticas_cache() -> dict[str, int]:
    """Contadores de aciertos/fallos de la caché (T1.6)."""
    return _cache.stats


def formularios_habilitados(username: str, *, engine: Engine | None = None) -> list[FormularioInfo]:
    """Formularios que el usuario puede consultar con el bot."""
    filas = run_query(FORMULARIOS_HABILITADOS, {"username": username}, engine=engine)
    return [FormularioInfo.desde_fila(fila) for fila in filas]


def formulario_existe(cod_form: int, *, engine: Engine | None = None) -> bool:
    """¿Existe y está activo ese formulario en el negocio? (lo exige la administración, T10.4).

    El administrador del contexto puede tocar **cualquier** formulario que exista (D82), así que
    esta comprobación **no** depende de los formularios habilitados del usuario: mira `FORMULARIO`.
    """
    filas = run_query(FORMULARIO_EXISTE, {"cod_form": cod_form}, engine=engine)
    return bool(filas) and int(filas[0]["n"] or 0) > 0


def formularios_habilitados_cache(
    username: str, *, engine: Engine | None = None
) -> list[FormularioInfo]:
    """Como `formularios_habilitados`, pero con caché TTL."""
    clave = f"formularios:{username}"
    cacheado = _cache.get(clave)
    if cacheado is not None:
        return list(cacheado)
    return list(_cache.set(clave, formularios_habilitados(username, engine=engine)))


def campos_de_formulario(
    cod_form: int, username: str, *, engine: Engine | None = None
) -> list[CampoCatalogo]:
    """Campos del formulario (con caché TTL; la clave incluye el usuario)."""
    clave = f"campos:{username}:{cod_form}"
    cacheado = _cache.get(clave)
    if cacheado is not None:
        return list(cacheado)
    return list(_cache.set(clave, listar_campos(cod_form, username, engine=engine)))


def valores_de_lista_de_campo(
    cod_form: int, username: str, campo: str, *, engine: Engine | None = None
) -> list[ValorDeLista]:
    """Valores (código ↔ mostrado) de una lista de selección, con caché TTL."""
    clave = f"lista:{username}:{cod_form}:{campo}"
    cacheado = _cache.get(clave)
    if cacheado is not None:
        return list(cacheado)
    return list(
        _cache.set(clave, listar_valores_de_lista(cod_form, username, campo, engine=engine))
    )


def estados_de_formulario(
    cod_form: int, username: str, *, engine: Engine | None = None
) -> list[str]:
    """Estados (workflow) presentes en el formulario, con caché TTL."""
    clave = f"estados:{username}:{cod_form}"
    cacheado = _cache.get(clave)
    if cacheado is not None:
        return list(cacheado)

    estados = [
        str(fila["Estado"] or "")
        for fila in run_query(
            ESTADOS_DEL_FORMULARIO, {"cod_form": cod_form, "username": username}, engine=engine
        )
    ]
    return list(_cache.set(clave, estados))


def formulario_de_correlativo(
    username: str, correlativo: str, *, engine: Engine | None = None
) -> FormularioInfo | None:
    """Infiere el formulario a partir del prefijo del correlativo (RF-3).

    Se usa el prefijo **tal como lo devuelve la BD** (`COM1`, no `COM`, ver D24) y, si varios
    encajan, gana el más largo.
    """
    objetivo = (correlativo or "").strip().upper()
    if not objetivo:
        return None

    candidatos = [
        formulario
        for formulario in formularios_habilitados_cache(username, engine=engine)
        if formulario.prefijo and objetivo.startswith(formulario.prefijo.upper())
    ]
    if not candidatos:
        return None
    return max(candidatos, key=lambda formulario: len(formulario.prefijo))


def resolver_formulario(
    username: str,
    *,
    cod_form: int | None = None,
    correlativo: str | None = None,
    texto: str | None = None,
    umbral: float | None = None,
    engine: Engine | None = None,
) -> FormularioInfo | None:
    """Determina el formulario del turno: por código, por correlativo o por nombre."""
    habilitados = formularios_habilitados_cache(username, engine=engine)

    if cod_form is not None:
        return next((f for f in habilitados if f.cod_form == cod_form), None)

    if correlativo:
        return formulario_de_correlativo(username, correlativo, engine=engine)

    if texto:
        limite = umbral if umbral is not None else float(get_settings().fuzzy_threshold)
        mejores = ordenar_por_coincidencia(
            texto,
            habilitados,
            clave=lambda formulario: formulario.texto_busqueda(),
            limite=1,
            umbral=limite,
        )
        if mejores:
            return mejores[0][1]

    return None


def buscar_campo(
    username: str,
    texto: str,
    *,
    cod_form: int | None = None,
    limite: int = 5,
    umbral: float | None = None,
    engine: Engine | None = None,
) -> list[CoincidenciaCampo]:
    """Campos del formulario más parecidos a lo que ha escrito el usuario.

    Puntúa la etiqueta, el nombre del campo y el grupo, y también los **valores de las listas
    de selección**, de modo que \"dólares\" encuentre el campo *Tipo de moneda*.

    Si la comparación directa no devuelve **nada**, se prueba, en este orden:

    1. El **contexto de negocio del formulario** (`_campos_del_contexto`, T10.2): el vocabulario
       que un administrador cargó para *ese* formulario («concepto» → *Descripción*), evaluado
       como **frase completa**.
    2. Las **palabras sueltas** de la consulta (`_campos_por_partes`, T9.12).
    3. El **vocabulario del formulario como sustitución** (`variantes_del_vocabulario`, T10.7): la
       palabra suelta y la **sustitución dentro de la frase**, leídas de la base de datos. Es el
       último escalón de la red y solo actúa si nada de lo anterior resolvió nada.

    **Por qué el contexto va antes de las palabras sueltas.** El contexto entra cuando lo que dice
    el usuario se parece a la **frase completa** que el negocio registró para ese formulario
    («importe facturado»), y eso es coincidencia de frase, no de palabra suelta; la red de T9.12,
    en cambio, prueba palabras por separado y devuelve la vecindad («importe» → `IMPORTE` **y**
    `IMPORTENETO`, `PERCEPCINIMPORTE`…) que es justo donde el agente se equivocó en T9.11 (sumó el
    IGV). Medido: sin contexto, «importe facturado» devuelve **5 candidatos** en el `1116` y en el
    `1127`; con el término anclado, **uno**. Lo que no cambia es lo de arriba: si el catálogo
    encuentra la palabra del usuario, el contexto **ni se consulta** (la coincidencia literal
    sigue mandando, D67/D77 intactas).

    **El vocabulario es del formulario y vive en la base de datos** (D83, T10.7). El último escalón
    sale de `contexto_formulario`, así que el negocio lo ajusta sin desplegar y sin que el mismo
    término apunte a campos distintos en formularios distintos. A cambio, un formulario **sin
    contexto cargado no tiene este escalón**: `scripts/sembrar_contexto.py` copia el vocabulario a
    un formulario nuevo desde otro que ya lo tenga.
    """
    resultados = _campos_por_similitud(
        username, texto, cod_form=cod_form, limite=limite, umbral=umbral, engine=engine
    )
    if resultados or not norm(texto):
        return resultados

    # El formulario se resuelve **una vez** y se reutiliza: el contexto y el vocabulario son los dos
    # del formulario (no del proceso) y `_formulario_objetivo` ya está cacheado.
    objetivo = _formulario_objetivo(username, cod_form=cod_form, engine=engine)

    del_contexto = _campos_del_contexto(
        username, texto, cod_form=objetivo, limite=limite, umbral=umbral, engine=engine
    )
    if del_contexto:
        return del_contexto

    # Con **varias** palabras, la palabra literal es evidencia más fuerte que una sustitución por
    # vocabulario (T9.12). Medido en T9.11: «importe facturado importe del comprobante» resolvía por
    # sustitución a `MONTODEIGV` (92,2 —«Monto de IGV»—) y a `ADJUNTARCONFORMIDADDELSERVICIO`
    # (90,6 —«…/Valorización»—), y ese candidato **bloqueaba** la búsqueda de «importe», que existe
    # como etiqueta con puntuación plena. El agente usó el campo equivocado (sumó el IGV).
    if len(set(tokens_significativos(texto))) > 1:
        partes = _campos_por_partes(
            username, texto, cod_form=cod_form, limite=limite, umbral=umbral, engine=engine
        )
        if partes:
            return partes

    # El vocabulario del formulario (T10.7) cierra la red: palabra suelta y **sustitución dentro de
    # la frase** («monto bruto de la contratista» → «importe bruto de la contratista»). Antes esto
    # era un mapa en código (`catalog/sinonimos.py`); ahora sale de la base de datos, así que un
    # formulario sin contexto cargado no tiene este escalón (ver `docs/08_DECISIONES.md`, D83).
    #
    # La caché la llena el **turno** (`api/chat.py`) y el arranque del servicio. Si nadie lo hizo —
    # quien llame al catálogo fuera de un turno: un script, una prueba, el golden— la red se queda
    # sin vocabulario **en silencio**, y eso hay que poder verlo en el log.
    if objetivo is not None and not contexto_repo.esta_cargado(objetivo):
        _registro.warning("contexto_no_cargado", cod_form=objetivo)
    terminos = contexto_repo.terminos(objetivo) if objetivo is not None else ()
    for variante in variantes_del_vocabulario(texto, terminos):
        resultados = _campos_por_similitud(
            username, variante, cod_form=objetivo, limite=limite, umbral=umbral, engine=engine
        )
        if resultados:
            # Solo los comparables al mejor: la cola que roza el umbral entra por ruido de
            # similitud, no por significado (ver `MARGEN_VOCABULARIO`).
            corte = resultados[0].score - MARGEN_VOCABULARIO
            resultados = [
                coincidencia for coincidencia in resultados if coincidencia.score >= corte
            ]
            _registro.info(
                "busqueda_campo_por_vocabulario",
                texto=texto[:80],
                variante=variante,
                cod_form=objetivo,
                candidatos=len(resultados),
            )
            return resultados
    return []


def _campos_por_partes(
    username: str,
    texto: str,
    *,
    cod_form: int | None = None,
    limite: int = 5,
    umbral: float | None = None,
    engine: Engine | None = None,
) -> list[CoincidenciaCampo]:
    """Busca por **palabras sueltas** y une los candidatos (T9.12).

    **Por qué existe.** El agente junta varios campos en una sola consulta —«importe facturado
    importe del comprobante»—: la cobertura de `puntuar_etiqueta` se reparte entre las palabras y
    las que **no** están en la etiqueta («facturado», «comprobante») diluyen la puntuación por
    debajo del umbral, así que la búsqueda volvía **vacía aunque el campo existiera con esa palabra
    exacta**. Medido en T9.11 en dos formularios recién probados (`1116`, `1127`): con el resultado
    vacío el agente acababa **preguntando al usuario** por un importe que tenía delante.

    Se prueban las palabras **de la más larga a la más corta** (las distintivas del dominio son
    largas: «autodetracción», «valorizado») y se conserva el mejor score de cada campo, con el
    desempate de siempre: a igualdad de puntaje, la etiqueta más corta —que es la más específica—.
    Nada compite con las vías anteriores: `buscar_campo` solo llega aquí si la difusa y el
    contexto no devolvieron **nada**.
    """
    palabras = sorted(tokens_significativos(texto), key=lambda token: (-len(token), token))
    if len(set(palabras)) < 2:
        # Con una sola palabra ya lo intentó la difusa: repetirla no aporta nada.
        return []

    encontrados: dict[str, CoincidenciaCampo] = {}
    for palabra in palabras[:MAX_PARTES]:
        for coincidencia in _campos_por_similitud(
            username, palabra, cod_form=cod_form, limite=limite, umbral=umbral, engine=engine
        ):
            actual = encontrados.get(coincidencia.campo.nombre_campo)
            if actual is None or coincidencia.score > actual.score:
                encontrados[coincidencia.campo.nombre_campo] = coincidencia
    if not encontrados:
        return []

    ordenados = sorted(
        encontrados.values(),
        key=lambda coincidencia: (
            -coincidencia.score,
            len(coincidencia.campo.etiqueta),
            coincidencia.campo.nombre_campo,
        ),
    )[:limite]
    corte = ordenados[0].score - MARGEN_PARTES
    resultados = [coincidencia for coincidencia in ordenados if coincidencia.score >= corte]
    _registro.info(
        "busqueda_campo_por_partes",
        texto=texto[:80],
        palabras=palabras[:MAX_PARTES],
        candidatos=len(resultados),
    )
    return resultados


def _formulario_objetivo(
    username: str, *, cod_form: int | None = None, engine: Engine | None = None
) -> int | None:
    """Formulario sobre el que buscar: el indicado o, si solo hay uno, el único habilitado.

    Devuelve `None` cuando no se puede decidir (sin `cod_form` y con varios formularios): buscar
    en cualquiera de ellos sería mezclar catálogos distintos y responder con el campo de otro
    formulario.
    """
    if cod_form is not None:
        return cod_form
    habilitados = formularios_habilitados_cache(username, engine=engine)
    return habilitados[0].cod_form if len(habilitados) == 1 else None


def _campos_del_contexto(
    username: str,
    texto: str,
    *,
    cod_form: int | None = None,
    limite: int = 5,
    umbral: float | None = None,
    engine: Engine | None = None,
) -> list[CoincidenciaCampo]:
    """Campos que el **contexto de negocio del formulario** da por resueltos (T10.2, RF-25).

    **Qué resuelve.** El vocabulario que no está en el catálogo: en el `1092`, «concepto» no
    existe como campo ni como palabra del catálogo, y el usuario que lo probó se quedó con
    `CAMPO_NO_RECONOCIDO`; el administrador de *ese* formulario puede cargar «concepto» →
    *Descripción* sin desplegar nada. En el `1116` y el `1127`, «importe facturado» apunta a
    `IMPORTE` aunque la etiqueta sea *Importe* a secas (medido en T9.11/D76).

    **Dos formas de resolver, y este orden importa.** Si el término **ancla** a un campo
    (`EntradaDeContexto.campo`), se comprueba que ese campo exista en el catálogo del usuario y se
    devuelve **solo él**, con `PUNTUACION_ANCLA`: es una decisión de negocio, no una sugerencia, y
    devolver más candidatos alrededor solo le da al agente dónde equivocarse (medido: con el
    anclaje, «importe facturado» pasa de cinco candidatos a uno). Los anclados se miran **antes**
    que las palabras, porque el ancla es lo que el negocio decidió para esa frase. Si el término no
    ancla, se prueban las **palabras** de su `valor` con la misma mecánica que el vocabulario del
    formulario —el corte por `MARGEN_VOCABULARIO` incluido—, porque una red que arrastra la cola del
    umbral mete ruido de similitud en lugar de significado.

    **El contexto es del formulario, no del proceso:** sin `cod_form` (o con varios formularios
    habilitados y ninguno indicado) no se usa, para no aplicar el vocabulario de un formulario a
    otro. Un formulario sin contexto cargado no entra aquí y se comporta **exactamente** como
    antes de la Fase 10.
    """
    objetivo = _formulario_objetivo(username, cod_form=cod_form, engine=engine)
    if objetivo is None:
        return []

    aplicables = terminos_aplicables(texto, contexto_repo.terminos(objetivo))
    if not aplicables:
        return []

    campos = campos_de_formulario(objetivo, username, engine=engine)
    for termino in aplicables:
        if not termino.campo:
            continue
        campo = _campo_por_nombre(campos, termino.campo)
        if campo is None:
            # El término apunta a un campo que el usuario no ve (o que ya no existe): se deja
            # constancia y se sigue por palabras, en vez de devolver un campo inventado.
            _registro.warning(
                "contexto_campo_inexistente",
                cod_form=objetivo,
                clave=termino.clave[:80],
                campo=termino.campo[:80],
            )
            continue
        valores: tuple[ValorDeLista, ...] = ()
        if campo.tiene_lista:
            valores = tuple(
                valores_de_lista_de_campo(objetivo, username, campo.nombre_campo, engine=engine)
            )
        _registro.info(
            "busqueda_campo_por_contexto",
            texto=texto[:80],
            cod_form=objetivo,
            clave=termino.clave[:80],
            campo=campo.nombre_campo,
            anclado=True,
        )
        return [CoincidenciaCampo(campo=campo, score=PUNTUACION_ANCLA, valores_lista=valores)]

    for termino in aplicables:
        for palabra in termino.palabras:
            resultados = _campos_por_similitud(
                username,
                palabra,
                cod_form=objetivo,
                limite=limite,
                umbral=umbral,
                engine=engine,
            )
            if resultados:
                corte = resultados[0].score - MARGEN_VOCABULARIO
                resultados = [
                    coincidencia for coincidencia in resultados if coincidencia.score >= corte
                ]
                _registro.info(
                    "busqueda_campo_por_contexto",
                    texto=texto[:80],
                    cod_form=objetivo,
                    clave=termino.clave[:80],
                    palabra=palabra[:80],
                    anclado=False,
                    candidatos=len(resultados),
                )
                return resultados
    return []


def _campo_por_nombre(campos: list[CampoCatalogo], nombre: str) -> CampoCatalogo | None:
    """Busca un campo por **nombre técnico o etiqueta**, como se escriba en el contexto.

    Se comparan las dos formas porque quien administra el contexto escribe lo que ve el usuario
    («Importe») y quien revisa el formulario copia el nombre del campo (`IMPORTE`); exigir una de
    las dos obligaría a adivinar cuál.
    """
    objetivo_codigo = norm_code(nombre)
    objetivo_etiqueta = norm(nombre)
    for campo in campos:
        if objetivo_codigo and norm_code(campo.nombre_campo) == objetivo_codigo:
            return campo
        if objetivo_etiqueta and norm(campo.etiqueta) == objetivo_etiqueta:
            return campo
    return None


def _campos_por_similitud(
    username: str,
    texto: str,
    *,
    cod_form: int | None = None,
    limite: int = 5,
    umbral: float | None = None,
    engine: Engine | None = None,
) -> list[CoincidenciaCampo]:
    """Búsqueda difusa **pura** (sin el vocabulario del formulario): el cuerpo histórico."""
    objetivo = _formulario_objetivo(username, cod_form=cod_form, engine=engine)
    if objetivo is None:
        return []

    puntuados: list[tuple[float, CampoCatalogo, tuple[ValorDeLista, ...]]] = []
    for campo in campos_de_formulario(objetivo, username, engine=engine):
        valores: tuple[ValorDeLista, ...] = ()
        score_etiqueta = puntuar_etiqueta(texto, f"{campo.etiqueta} {campo.nombre_campo}")
        score_grupo = puntuar_etiqueta(texto, campo.grupo) if campo.grupo else 0.0
        if campo.tiene_lista:
            valores = tuple(
                valores_de_lista_de_campo(objetivo, username, campo.nombre_campo, engine=engine)
            )
        score_valores = (
            max((puntuar_etiqueta(texto, valor.mostrado) for valor in valores), default=0.0)
            if valores
            else 0.0
        )
        # Señales separadas a propósito (D38): el grupo ("Datos de la detracción") y los valores
        # de una lista son señales **más débiles** que la etiqueta o el nombre del campo. Sin
        # amortiguarlas, "detracción" apuntaba a *Indicaciones* —cuyo grupo la menciona— en lugar
        # de a *Detracción / Retención (%)* o a *¿Ha realizado el pago de la autodetracción?*.
        score = max(score_etiqueta, FACTOR_GRUPO * score_grupo, FACTOR_VALOR_LISTA * score_valores)
        puntuados.append((score, campo, valores))

    # A igualdad de puntaje gana la etiqueta más corta: es la más específica (p. ej. distingue
    # "¿Ha realizado el pago de la autodetracción?" de "Adjuntar constancia de pago…").
    puntuados.sort(key=lambda item: (-item[0], len(item[1].etiqueta), item[1].nombre_campo))
    limite_efectivo = umbral if umbral is not None else float(get_settings().fuzzy_threshold)
    return [
        CoincidenciaCampo(campo=campo, score=score, valores_lista=valores)
        for score, campo, valores in puntuados[:limite]
        if score >= limite_efectivo
    ]


def resolver_valor_de_lista(
    cod_form: int,
    username: str,
    campo: str,
    texto: str,
    *,
    umbral: float | None = None,
    engine: Engine | None = None,
) -> ValorDeLista | None:
    """Traduce lo que escribe el usuario (\"dólares\") al valor mostrado de la lista.

    Los filtros SQL comparan por el valor **exacto** (`ValorListaSeleccion`), así que esta
    resolución es el paso previo: primero exacta/normalizada y luego difusa.
    """
    valores = valores_de_lista_de_campo(cod_form, username, campo, engine=engine)
    if not valores:
        return None

    limite = umbral if umbral is not None else float(get_settings().fuzzy_threshold)
    mejores = ordenar_por_coincidencia(
        texto,
        valores,
        clave=lambda valor: f"{valor.mostrado} {valor.codigo}",
        limite=1,
        umbral=limite,
    )
    return mejores[0][1] if mejores else None
