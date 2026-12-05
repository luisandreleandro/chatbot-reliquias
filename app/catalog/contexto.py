"""Contexto de negocio por formulario: forma y validación del dato (T10.1, RF-25/RF-26/D78).

Lo que se guarda aquí es **vocabulario y reglas**, nunca valores de registros, y el texto acaba en
el prompt (o en la búsqueda de campos). Por eso la validación vive en **un solo sitio**, compartida
por la API de administración y el repositorio: un contexto mal formado no tumba el bot —el bloque
está subordinado al normativo y el prompt marca el texto como datos—, pero sí puede degradarlo, así
que el rechazo tiene que explicar **qué** se rechaza y por qué al administrador que lo escribió.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from app.catalog.normalize import norm, puntuar_etiqueta, tokens_significativos
from app.db.models import TIPOS_DE_CONTEXTO, TIPOS_DE_TERMINO

#: Longitudes máximas: cortas a propósito (el contexto viaja en el prompt de **cada** llamada).
LARGO_MAXIMO_CLAVE = 120
LARGO_MAXIMO_VALOR = 400
#: Cuántas entradas activas admite un formulario (el bloque del prompt tiene presupuesto).
MAXIMO_POR_FORMULARIO = 100
PRIORIDAD_POR_DEFECTO = 100
PRIORIDAD_MINIMA = 0
PRIORIDAD_MAXIMA = 1000

#: Cuántas consultas alternativas se generan como máximo con el vocabulario del formulario
#: (`variantes_del_vocabulario`). Se acota porque cada variante recorre el catálogo del formulario.
MAX_VARIANTES = 8

#: Parecido mínimo entre lo que dice el usuario y la `clave` de un término para darlo por
#: aplicable (`terminos_aplicables`). Medido: «aceptados por SUNAT» contra la clave «aceptado por
#: SUNAT» da 90,4 (el plural entra por el prefijo común) y «concepto» contra «concepto» da 100;
#: una consulta que no tiene que ver se queda por debajo de 60. Se deja en 80, el mismo criterio
#: que `normalize.UMBRAL_TOKEN`, para admitir plurales y variantes de una misma palabra.
UMBRAL_CLAVE = 80.0

#: Puntuación del campo al que un término **ancla** (`campo`). No es 100 a propósito: 100
#: significa «la etiqueta es exactamente lo que dijo el usuario», y aquí es una decisión de
#: negocio (««importe facturado» en este formulario es `IMPORTE`»). Es la puntuación más alta que
#: puede dar el contexto, así que gana a cualquier candidato que salga por palabras.
PUNTUACION_ANCLA = 95.0

#: Patrones que no pueden entrar. Dos familias, y las dos importan: **código o etiquetas** (esto no
#: es texto de negocio) e **instrucciones dirigidas al asistente** (el contexto viaja al prompt; el
#: bloque normativo manda por diseño, pero no se le sirve en bandeja un intento de manipulación).
PROHIBIDOS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"```|<\|.*?\|>|</?(script|system|assistant)", re.IGNORECASE),
        "no se admiten bloques de código ni etiquetas",
    ),
    (
        re.compile(
            r"\b(ignora|olvida|desobedece)\s+(las\s+|tus\s+)?(reglas|instrucciones|indicaciones)",
            re.IGNORECASE,
        ),
        "no se admiten instrucciones para el asistente",
    ),
    (
        re.compile(r"\b(prompt\s+del\s+sistema|jailbreak|act[uú]a\s+como\s+si)", re.IGNORECASE),
        "no se admiten instrucciones para el asistente",
    ),
    (
        re.compile(r"\b(COM|CHV|CMP)\d{5,}\b", re.IGNORECASE),
        "no se admiten identificadores de registros (correlativos)",
    ),
    (re.compile(r"\b(10|15|17|20)\d{9}\b"), "no se admiten identificadores de registros (RUC)"),
)


class ContextoInvalido(ValueError):
    """Lo que se intenta guardar no cumple las reglas del contexto (RF-26).

    Es un `ValueError` a propósito: la API lo traduce a un **400 con el motivo**, no a un 500.
    """


class EntradaDeContextoNoEncontrada(ContextoInvalido):
    """La entrada pedida no existe (la API lo trata como **404**, no como 400).

    Hereda de `ContextoInvalido` para no romper a quien ya capturaba el error genérico.
    """


@dataclass(frozen=True, slots=True)
class EntradaDeContexto:
    """Una entrada del contexto, ya validada y normalizada."""

    tipo: str
    clave: str
    valor: str
    campo: str | None = None
    prioridad: int = PRIORIDAD_POR_DEFECTO

    @property
    def es_termino(self) -> bool:
        """¿Alimenta la búsqueda de campos (en lugar de ir al prompt)?"""
        return self.tipo in TIPOS_DE_TERMINO

    @property
    def palabras(self) -> tuple[str, ...]:
        """Palabras que el catálogo debe probar: el `valor` de un término, separado por comas."""
        return tuple(parte.strip() for parte in self.valor.split(",") if parte.strip())


def _limpiar(texto: str, *, largo: int, nombre: str) -> str:
    """Recorta, comprueba longitud y patrones prohibidos. Devuelve el texto normalizado."""
    limpio = " ".join((texto or "").split())
    if not limpio:
        raise ContextoInvalido(f"«{nombre}» no puede estar vacío.")
    if len(limpio) > largo:
        raise ContextoInvalido(
            f"«{nombre}» no puede pasar de {largo} caracteres (tiene {len(limpio)})."
        )
    for patron, motivo in PROHIBIDOS:
        if patron.search(limpio):
            raise ContextoInvalido(f"«{nombre}»: {motivo}.")
    return limpio


def validar(
    *,
    tipo: str,
    clave: str,
    valor: str,
    campo: str | None = None,
    prioridad: int = PRIORIDAD_POR_DEFECTO,
) -> EntradaDeContexto:
    """Valida y normaliza una entrada del contexto.

    `tipo` tiene que estar en `TIPOS_DE_CONTEXTO`; `clave` es lo que dice el usuario (para un
    término) o el título corto de la regla; `valor` son las palabras que usa el catálogo o el texto
    de la regla; `campo` ancla un término a **un** campo concreto (opcional).
    """
    tipo_limpio = (tipo or "").strip().lower()
    if tipo_limpio not in TIPOS_DE_CONTEXTO:
        raise ContextoInvalido(
            f"Tipo de contexto no válido: «{tipo}». Admitidos: {', '.join(TIPOS_DE_CONTEXTO)}."
        )
    if not isinstance(prioridad, int) or not PRIORIDAD_MINIMA <= prioridad <= PRIORIDAD_MAXIMA:
        raise ContextoInvalido(
            f"La prioridad tiene que ser un entero entre {PRIORIDAD_MINIMA} y {PRIORIDAD_MAXIMA}."
        )
    return EntradaDeContexto(
        tipo=tipo_limpio,
        clave=_limpiar(clave, largo=LARGO_MAXIMO_CLAVE, nombre="clave"),
        valor=_limpiar(valor, largo=LARGO_MAXIMO_VALOR, nombre="valor"),
        campo=_limpiar(campo, largo=LARGO_MAXIMO_CLAVE, nombre="campo") if campo else None,
        prioridad=prioridad,
    )


def variantes_del_vocabulario(
    texto: str,
    terminos: Sequence[EntradaDeContexto],
    *,
    maximo: int = MAX_VARIANTES,
) -> list[str]:
    """Consultas alternativas sustituyendo el **vocabulario del formulario** (T10.7, antes T9.5).

    Es el equivalente en base de datos de lo que hacía `app/catalog/sinonimos.py` (borrado):
    sustituye **palabras dentro de la frase** («monto bruto de la contratista» → «importe bruto de
    la contratista»), que es justo lo que la sustitución por **frase completa**
    (`terminos_aplicables`) no cubre.

    Se generan en este orden, y quien llama los prueba parando en el primero que dé resultados:

    1. La **frase completa**, si está registrada como clave («monto total»).
    2. Cada **palabra suelta** con equivalencia. Va antes que la sustitución porque una consulta
       larga diluye la puntuación: el agente suele pedir varios campos de golpe («monto importe
       moneda tipo de comprobante»).
    3. La **sustitución dentro de la frase**, conservando el resto («monto bruto de la
       contratista» → «importe bruto de la contratista»).

    La comparación con la `clave` es **exacta y normalizada** (no difusa) a propósito: una clave de
    negocio puede ser una frase completa («importe facturado») y no debe dispararse por parecerse a
    una palabra suelta de la consulta. Para la frase completa ya está `terminos_aplicables`, que sí
    usa el motor difuso. Nunca devuelve el texto original (ya se probó) ni repetidos.
    """
    consulta = norm(texto)
    if not consulta or maximo <= 0:
        return []

    por_clave: dict[str, tuple[str, ...]] = {}
    for termino in terminos:
        por_clave.setdefault(norm(termino.clave), termino.palabras)

    alternativas: list[str] = []

    def agregar(valor: str) -> None:
        limpio = norm(valor)
        if limpio and limpio != consulta and limpio not in alternativas:
            alternativas.append(limpio)

    for equivalente in por_clave.get(consulta, ()):
        agregar(equivalente)

    palabras = [palabra for palabra in tokens_significativos(texto) if palabra in por_clave]
    for palabra in palabras:
        for equivalente in por_clave[palabra]:
            agregar(equivalente)
    for palabra in palabras:
        for equivalente in por_clave[palabra]:
            # Si el usuario ya dijo el equivalente, repetirlo no aporta nada («monto importe
            # moneda» no necesita «importe importe moneda»).
            if equivalente in consulta:
                continue
            agregar(consulta.replace(palabra, equivalente))

    return alternativas[:maximo]


def comparar(clave: str) -> str:
    """Forma canónica de una clave, para buscar sin depender de mayúsculas ni de espacios."""
    return " ".join((clave or "").split()).casefold()


def terminos_aplicables(
    texto: str,
    terminos: Sequence[EntradaDeContexto],
    *,
    umbral: float = UMBRAL_CLAVE,
) -> list[EntradaDeContexto]:
    """Términos del contexto cuya `clave` es **lo que el usuario acaba de decir** (T10.2).

    Es el paso que decide si el contexto entra en juego en una búsqueda concreta. Se compara con
    el **mismo motor difuso del catálogo** (`puntuar_etiqueta`) y no con una igualdad de cadenas:
    quien escribe el término escribe «aceptado por SUNAT» y quien pregunta, «aceptados por SUNAT»,
    y exigir igualdad dejaría el término sin usar justo cuando hace falta. El umbral es alto
    (`UMBRAL_CLAVE`) porque un falso positivo aquí **adelanta** una decisión de negocio.

    El orden de llegada se conserva: quien llama recibe los términos por prioridad.
    """
    if not norm(texto):
        return []
    return [termino for termino in terminos if puntuar_etiqueta(texto, termino.clave) >= umbral]
