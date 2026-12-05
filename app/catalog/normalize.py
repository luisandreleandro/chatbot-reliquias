"""Normalización de texto y extracción de identificadores.

Se usa para comparar etiquetas, secciones y valores sin depender de tildes, mayúsculas ni
puntuación (las secciones del checklist contienen comas y tildes; ver
`docs/09_DICCIONARIO_DATOS.md §5`). Incluye la puntuación por similitud que resuelve campos
cuando el usuario solo dice un fragmento de la etiqueta (`09 §3.3`).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable
from typing import TypeVar

from rapidfuzz import fuzz

T = TypeVar("T")

CORRELATIVO_RE = re.compile(r"\b([A-Z]{2,6}\d{4,})\b")
RUC_RE = re.compile(r"\b(\d{11})\b")

# `IGNORECASE` es necesario: `norm` trabaja en minúsculas y `norm_code` en mayúsculas.
_NO_ALFANUMERICO = re.compile(r"[^0-9a-z\s]+", re.IGNORECASE)
_ESPACIOS = re.compile(r"\s+")

# Palabras funcionales del español: no aportan al comparar una etiqueta con la pregunta.
PALABRAS_VACIAS: frozenset[str] = frozenset(
    {
        "a",
        "al",
        "algo",
        "ante",
        "bajo",
        "cada",
        "como",
        "con",
        "contra",
        "cual",
        "cuales",
        "cuando",
        "de",
        "del",
        "desde",
        "donde",
        "el",
        "ella",
        "ellos",
        "en",
        "entre",
        "era",
        "es",
        "esa",
        "ese",
        "eso",
        "esta",
        "estan",
        "este",
        "esto",
        "estos",
        "fue",
        "ha",
        "han",
        "hasta",
        "la",
        "las",
        "le",
        "les",
        "lo",
        "los",
        "mas",
        "me",
        "mi",
        "mis",
        "muy",
        "no",
        "nos",
        "o",
        "os",
        "otra",
        "otro",
        "para",
        "pero",
        "por",
        "que",
        "se",
        "según",
        "ser",
        "si",
        "sin",
        "sobre",
        "son",
        "su",
        "sus",
        "te",
        "tiene",
        "tienen",
        "tu",
        "un",
        "una",
        "uno",
        "y",
        "ya",
    }
)

# Umbral de similitud entre dos palabras sueltas para considerarlas el mismo término.
# 80 (no 85) para admitir variantes verbales frecuentes en las etiquetas: "pagado"/"pago".
UMBRAL_TOKEN = 80.0

# Prefijo común (en caracteres) para aceptar variantes de una misma palabra
# ("afectos"/"afecta", "comprobantes"/"comprobante").
PREFIJO_MINIMO = 5

# `fuzz.partial_ratio` se infla cuando la consulta es corta frente a una etiqueta larga
# ("capital de Francia" puntuaba 58 contra una etiqueta de detracción), así que se usa
# amortiguado y solo como señal secundaria.
FACTOR_PARCIAL = 0.75

# Sinónimos del usuario → valor canónico de checklist (`09_DICCIONARIO_DATOS.md §5`).
CHECKLIST_SYNONYMS: dict[str, str] = {
    "cumple": "CUMPLE",
    "si cumple": "CUMPLE",
    "conforme": "CUMPLE",
    "conformes": "CUMPLE",
    "no cumple": "NO CUMPLE",
    "no cumple con": "NO CUMPLE",
    "incumple": "NO CUMPLE",
    "incumplimiento": "NO CUMPLE",
    "incumplimientos": "NO CUMPLE",
    "no conforme": "NO CUMPLE",
    "no conformes": "NO CUMPLE",
    "nc": "NO CUMPLE",
    "no aplica": "NO APLICA",
    "no aplicable": "NO APLICA",
    "n a": "NO APLICA",
    "na": "NO APLICA",
}

CHECKLIST_VALUES: tuple[str, ...] = ("CUMPLE", "NO CUMPLE", "NO APLICA")


def strip_accents(value: str) -> str:
    """Devuelve el texto sin diacríticos (conserva mayúsculas y puntuación)."""
    descompuesto = unicodedata.normalize("NFKD", value)
    return "".join(caracter for caracter in descompuesto if not unicodedata.combining(caracter))


def norm(value: str) -> str:
    """Normaliza para comparar: minúsculas, sin tildes, sin puntuación, espacios simples."""
    sin_tildes = strip_accents(value).lower()
    espaciado = _NO_ALFANUMERICO.sub(" ", sin_tildes)
    return _ESPACIOS.sub(" ", espaciado).strip()


def norm_code(value: str) -> str:
    """Normaliza identificadores: mayúsculas, sin tildes ni puntuación."""
    sin_tildes = strip_accents(value).upper()
    return _ESPACIOS.sub(" ", _NO_ALFANUMERICO.sub(" ", sin_tildes)).strip().replace(" ", "")


def extract_correlativo(text: str) -> str | None:
    """Extrae el primer correlativo (`CHV0000000001`, `COM1000000011`) del texto."""
    encontrados = extract_correlativos(text)
    return encontrados[0] if encontrados else None


def extract_correlativos(text: str) -> list[str]:
    """Extrae todos los correlativos distintos, en orden de aparición y en mayúsculas."""
    normalizado = strip_accents(text).upper()
    vistos: list[str] = []
    for coincidencia in CORRELATIVO_RE.finditer(normalizado):
        valor = coincidencia.group(1)
        if valor not in vistos:
            vistos.append(valor)
    return vistos


def extract_ruc(text: str) -> str | None:
    """Extrae el primer RUC peruano (11 dígitos) del texto."""
    coincidencia = RUC_RE.search(text)
    return coincidencia.group(1) if coincidencia else None


def normalize_checklist_result(value: str) -> str | None:
    """Traduce la expresión del usuario al valor canónico de checklist.

    Devuelve `None` si no se reconoce (el llamador debe pedir aclaración).
    """
    candidato = norm(value).replace(" ", "")
    if not candidato:
        return None

    for canonico in CHECKLIST_VALUES:
        if norm(canonico).replace(" ", "") == candidato:
            return canonico

    return CHECKLIST_SYNONYMS.get(norm(value))


def tokens(value: str) -> list[str]:
    """Divide el texto normalizado en palabras."""
    return [token for token in norm(value).split(" ") if token]


def tokens_significativos(value: str) -> list[str]:
    """Palabras que aportan significado (sin palabras vacías)."""
    significativos = [token for token in tokens(value) if token not in PALABRAS_VACIAS]
    return significativos or tokens(value)


def compacta(value: str) -> str:
    """Texto sin separadores: une las palabras significativas.

    «Tipo de comprobante» → ``tipocomprobante``. Hace falta porque los nombres se escriben muchas
    veces como un identificador (`TIPODECOMPROBANTE`, `tipoComprobante`) y ahí el conector «de»
    desaparece, así que comparar palabra a palabra no encuentra nada (verificado: el modelo pidió
    filtrar por `TIPOCOMPROBANTE` y el campo real es `TIPODECOMPROBANTE`).
    """
    return "".join(tokens_significativos(value))


#: Longitud mínima para admitir coincidencia compacta por contenido (evita falsos positivos).
MINIMO_COMPACTO = 8


def _prefijo_comun(uno: str, otro: str) -> int:
    """Número de caracteres iniciales idénticos."""
    for indice, (caracter_uno, caracter_otro) in enumerate(zip(uno, otro, strict=False)):
        if caracter_uno != caracter_otro:
            return indice
    return min(len(uno), len(otro))


def _peso_token(token: str, tokens_etiqueta: tuple[str, ...]) -> float:
    """Peso de una palabra de la consulta dentro de la etiqueta (0.0 – 1.0).

    Premia, en este orden: palabra idéntica, fragmento de la palabra de la etiqueta,
    mismo prefijo (plurales y variantes) y, por último, similitud alta de `rapidfuzz`.
    """
    if token in tokens_etiqueta:
        return 1.0
    for candidato in tokens_etiqueta:
        if len(token) >= 4 and token in candidato:
            return 0.8
        if (
            len(token) >= PREFIJO_MINIMO
            and len(candidato) >= PREFIJO_MINIMO
            and _prefijo_comun(token, candidato) >= PREFIJO_MINIMO
        ):
            return 0.85
        if fuzz.ratio(token, candidato) >= UMBRAL_TOKEN:
            return 0.7
    return 0.0


def puntuar_etiqueta(consulta: str, etiqueta: str) -> float:
    """Similitud (0–100) entre lo que pregunta el usuario y una etiqueta/campo.

    Combina la **cobertura de palabras significativas**, ponderada por la **longitud de cada
    palabra**, con la similitud parcial **amortiguada** de `rapidfuzz`, de modo que
    "los comprobantes que están afectos a detracción" puntúa alto contra la etiqueta
    "¿El comprobante que está presentando está afecta a detracción?".

    La ponderación por longitud es importante: las palabras distintivas del dominio son largas
    ("autodetracción", "valorizado") y no deben diluirse frente a palabras cortas que el usuario
    añade al preguntar ("han", "esos"), ni al revés.

    Es una señal de **ordenación**: etiquetas muy parecidas entre sí ("detracción" vs
    "autodetracción") requieren el contexto de la conversación o la decisión del agente, y por eso
    `buscar_campo` devuelve el top-N con sus alternativas.
    """
    texto_consulta = norm(consulta)
    texto_etiqueta = norm(etiqueta)
    if not texto_consulta or not texto_etiqueta:
        return 0.0
    if texto_consulta == texto_etiqueta:
        return 100.0
    if texto_consulta in texto_etiqueta:
        return round(min(99.0, 90.0 + 10.0 * len(texto_consulta) / len(texto_etiqueta)), 2)

    # Misma idea, pero sin conectores ni espacios: `TIPOCOMPROBANTE` debe encontrar
    # `TIPODECOMPROBANTE`.
    una_compacta = compacta(consulta)
    if len(una_compacta) >= MINIMO_COMPACTO:
        otra_compacta = compacta(etiqueta)
        if una_compacta == otra_compacta:
            return 100.0
        if una_compacta in otra_compacta:
            return round(min(99.0, 90.0 + 10.0 * len(una_compacta) / len(otra_compacta)), 2)

    palabras_etiqueta = tuple(tokens_significativos(etiqueta))
    palabras_consulta = tokens_significativos(consulta)
    longitud = sum(len(token) for token in palabras_consulta)
    if longitud:
        pesos = sum(
            _peso_token(token, palabras_etiqueta) * len(token) for token in palabras_consulta
        )
        cobertura = 100.0 * pesos / longitud
    else:
        cobertura = 0.0

    parcial = FACTOR_PARCIAL * float(fuzz.partial_ratio(texto_consulta, texto_etiqueta))
    return round(max(cobertura, parcial), 2)


def ordenar_por_coincidencia(
    consulta: str,
    candidatos: Iterable[T],
    *,
    clave: Callable[[T], str],
    limite: int = 5,
    umbral: float = 0.0,
) -> list[tuple[float, T]]:
    """Ordena candidatos por similitud con la consulta y devuelve los mejores.

    Devuelve pares `(score, candidato)` de mayor a menor, filtrando por `umbral` y `limite`.
    """
    puntuados = [(puntuar_etiqueta(consulta, clave(item)), item) for item in candidatos]
    puntuados.sort(key=lambda par: (-par[0], clave(par[1])))
    return [(score, item) for score, item in puntuados[:limite] if score >= umbral]
