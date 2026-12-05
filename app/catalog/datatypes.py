"""Interpretación y formateo de `Valor` según `TipoDato` (T1.4).

Tipos **reales** observados el 2026-09-29 con `scripts/discover_catalog.py`
(ver `docs/09_DICCIONARIO_DATOS.md §3.1`):

======  ==========================================================================
Tipo    Contenido observado
======  ==========================================================================
NUMERIC ``2580``, ``12.00``, ``0.0``, ``''`` → punto decimal, sin separador de miles
TEXT    texto libre, códigos/RUC (``20513338881``) y booleanos ``SI``/``NO``
DATE    ISO-8601 en **UTC**: ``2026-07-17T05:00:00.000`` (= 00:00 en Lima)
USERLIST correo del usuario
CHECKLIST ``CUMPLE`` / ``NO CUMPLE`` / ``NO APLICA``
FILE    nombre de archivo adjunto (``...PDF``), a menudo vacío
CALCULATED valor calculado; puede ser compuesto (``RUC|01|E001|183|...``)
LABEL   etiqueta sin valor (siempre vacío)
======  ==========================================================================

Reglas de respuesta: vacío o ``'NULL'`` ⇒ **"sin dato"** (nunca 0); solo ``NUMERIC`` se
agrega; los tipos compuestos o de archivo se citan literalmente.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from enum import StrEnum

# Perú no aplica horario de verano: un desplazamiento fijo evita depender de `tzdata`
# (que no siempre está disponible en Windows/contenedores slim).
ZONA_LIMA = timezone(timedelta(hours=-5), name="America/Lima")

#: Un día, para pasar de «hasta el día D» a «hasta la medianoche del día siguiente».
UN_DIA = timedelta(days=1)

SIN_DATO_TOKENS: frozenset[str] = frozenset({"", "null", "none", "nan", "-"})

BOOL_VERDADERO: frozenset[str] = frozenset({"si", "sí", "s", "1", "true", "verdadero", "x"})
BOOL_FALSO: frozenset[str] = frozenset({"no", "n", "0", "false", "falso"})

OPERACIONES_NUMERICAS: frozenset[str] = frozenset({"SUM", "AVG", "MIN", "MAX", "COUNT"})

#: Operadores de comparación que el agente puede usar al filtrar un campo.
#: Los de **rango** solo se admiten en campos de fecha (ver `rango_de_fecha`).
OPERADORES_DE_RANGO: tuple[str, ...] = ("<", "<=", ">", ">=")
OPERADORES_DE_COMPARACION: tuple[str, ...] = ("=", *OPERADORES_DE_RANGO)

CAMPOS_NO_CONSULTABLES: frozenset[str] = frozenset({"LABEL"})


class TipoLogico(StrEnum):
    """Tipo con el que el agente razona y responde."""

    NUMERIC = "NUMERIC"
    TEXT = "TEXT"
    DATE = "DATE"
    BOOL = "BOOL"
    USER = "USER"
    CHECKLIST = "CHECKLIST"
    FILE = "FILE"
    CALCULATED = "CALCULATED"
    LABEL = "LABEL"
    UNKNOWN = "UNKNOWN"


MAPA_TIPO_DATO: dict[str, TipoLogico] = {
    "NUMERIC": TipoLogico.NUMERIC,
    "TEXT": TipoLogico.TEXT,
    "DATE": TipoLogico.DATE,
    "DATETIME": TipoLogico.DATE,
    "USERLIST": TipoLogico.USER,
    "CHECKLIST": TipoLogico.CHECKLIST,
    "FILE": TipoLogico.FILE,
    "CALCULATED": TipoLogico.CALCULATED,
    "LABEL": TipoLogico.LABEL,
    "BOOLEAN": TipoLogico.BOOL,
    "BOOL": TipoLogico.BOOL,
}


@dataclass(frozen=True, slots=True)
class ValorInterpretado:
    """Resultado de interpretar un `Valor` de `UFN_FORMITEM_DETALLE`."""

    valor_crudo: str
    tipo_logico: TipoLogico
    sin_dato: bool
    texto: str
    agregable: bool
    numerico: Decimal | None = None
    booleano: bool | None = None
    fecha: datetime | None = None
    valor_mostrado: str | None = None
    advertencia: str | None = None


def mapear_tipo_dato(tipo_dato: str | None) -> TipoLogico:
    """Traduce el `TipoDato` de la BD a un tipo lógico (desconocido ⇒ `UNKNOWN`)."""
    if not tipo_dato:
        return TipoLogico.UNKNOWN
    return MAPA_TIPO_DATO.get(tipo_dato.strip().upper(), TipoLogico.UNKNOWN)


def es_sin_dato(valor: object) -> bool:
    """`True` si el valor es vacío, `None` o el literal `'NULL'` que devuelve la BD."""
    if valor is None:
        return True
    return str(valor).strip().lower() in SIN_DATO_TOKENS


def parse_decimal(valor: object) -> Decimal | None:
    """Convierte el `Valor` a `Decimal`; devuelve `None` si no es numérico."""
    if es_sin_dato(valor):
        return None
    texto = str(valor).strip().replace(",", "")
    try:
        return Decimal(texto)
    except (InvalidOperation, ValueError):
        return None


def parse_bool(valor: object) -> bool | None:
    """Interpreta `SI`/`NO` (y equivalentes); `None` si no es un booleano reconocible."""
    if es_sin_dato(valor):
        return None
    texto = str(valor).strip().lower()
    if texto in BOOL_VERDADERO:
        return True
    if texto in BOOL_FALSO:
        return False
    return None


def parse_fecha(valor: object) -> datetime | None:
    """Interpreta una fecha ISO-8601 y la expresa en hora de Lima.

    La BD serializa los *timestamps* en **UTC** (``2026-07-17T05:00:00.000`` = 00:00 en Lima);
    si el valor trae hora pero no zona, se asume UTC. Un valor **sin hora**
    (``YYYY-MM-DD``) se considera ya una fecha local y no se desplaza.
    """
    if es_sin_dato(valor):
        return None

    texto = str(valor).strip().replace("Z", "+00:00")
    try:
        momento = datetime.fromisoformat(texto)
    except ValueError:
        return None

    trae_hora = "T" in texto or " " in texto
    if not trae_hora:
        return momento.replace(tzinfo=ZONA_LIMA) if momento.tzinfo is None else momento
    if momento.tzinfo is None:
        momento = momento.replace(tzinfo=UTC)
    return momento.astimezone(ZONA_LIMA)


def formatear_numero(valor: Decimal, *, moneda: str | None = None) -> str:
    """Formatea un número en es-PE (miles ``,`` / decimales ``.``) y añade la moneda."""
    if moneda:
        return f"{valor:,.2f} {moneda.strip().upper()}"
    if valor == valor.to_integral_value():
        return f"{valor:,.0f}"
    return f"{valor:,.2f}"


def formatear_fecha(momento: date | datetime) -> str:
    """Formatea una fecha como ``dd/MM/yyyy`` (acepta `date` y `datetime`)."""
    return momento.strftime("%d/%m/%Y")


def hoy_en_lima(momento: datetime | None = None) -> date:
    """Fecha de **hoy** en hora de Lima (la del negocio), no la del servidor.

    Un servidor en UTC (o un contenedor sin `TZ` configurado) va cinco horas por delante: entre
    las 19:00 y la medianoche de Lima diría que ya es «mañana», y preguntas como «¿cuántos han
    vencido antes de hoy?» o «¿cuántos son de agosto?» contarían de más. La zona del negocio vive
    en `ZONA_LIMA` y **solo** ahí: el día del agente también tiene que salir de aquí.
    """
    instante = momento or datetime.now(UTC)
    if instante.tzinfo is None:  # pragma: no cover - defensa: nunca se pasa una hora sin zona
        instante = instante.replace(tzinfo=UTC)
    return instante.astimezone(ZONA_LIMA).date()


def interpretar(
    valor: object,
    tipo_dato: str | None,
    *,
    moneda: str | None = None,
    valor_lista: str | None = None,
) -> ValorInterpretado:
    """Interpreta un `Valor` según su `TipoDato` y produce el texto para el LLM.

    Es la única función que las tools deben usar para transformar valores: garantiza que
    "sin dato" nunca se confunda con 0 y que solo los numéricos sean agregables.

    Si el campo tiene **lista de selección** (RF-20), `valor_lista` es el valor mostrado y
    sustituye al código en el texto de respuesta; los números, fechas y booleanos conservan
    su formato legible (`Sí`/`No`), pero `valor_mostrado` siempre queda registrado.
    """
    base = _interpretar_base(valor, tipo_dato, moneda=moneda)
    mostrar = (valor_lista or "").strip() or None

    if mostrar is None or base.sin_dato:
        return replace(base, valor_mostrado=mostrar)
    if base.tipo_logico in (TipoLogico.DATE, TipoLogico.BOOL):
        return replace(base, valor_mostrado=mostrar)
    if base.tipo_logico is TipoLogico.NUMERIC and base.numerico is not None:
        return replace(base, valor_mostrado=mostrar)

    return replace(base, texto=mostrar, valor_mostrado=mostrar)


def _interpretar_base(
    valor: object,
    tipo_dato: str | None,
    *,
    moneda: str | None = None,
) -> ValorInterpretado:
    """Interpretación según el tipo, sin considerar el valor mostrado de la lista."""
    crudo = "" if valor is None else str(valor)
    tipo = mapear_tipo_dato(tipo_dato)

    if tipo is TipoLogico.NUMERIC:
        numero = parse_decimal(valor)
        if numero is None:
            return ValorInterpretado(
                valor_crudo=crudo,
                tipo_logico=tipo,
                sin_dato=True,
                texto="sin dato",
                agregable=False,
                advertencia="Valor NUMERIC vacío o no convertible.",
            )
        return ValorInterpretado(
            valor_crudo=crudo,
            tipo_logico=tipo,
            sin_dato=False,
            texto=formatear_numero(numero, moneda=moneda),
            agregable=True,
            numerico=numero,
        )

    if tipo is TipoLogico.DATE:
        momento = parse_fecha(valor)
        if momento is None:
            return ValorInterpretado(
                valor_crudo=crudo,
                tipo_logico=tipo,
                sin_dato=es_sin_dato(valor),
                texto="sin dato" if es_sin_dato(valor) else crudo,
                agregable=False,
                advertencia=None if es_sin_dato(valor) else "Fecha no reconocida.",
            )
        return ValorInterpretado(
            valor_crudo=crudo,
            tipo_logico=tipo,
            sin_dato=False,
            texto=formatear_fecha(momento),
            agregable=False,
            fecha=momento,
        )

    if es_sin_dato(valor):
        return ValorInterpretado(
            valor_crudo=crudo,
            tipo_logico=tipo,
            sin_dato=True,
            texto="sin dato",
            agregable=False,
        )

    if tipo is TipoLogico.CHECKLIST:
        return ValorInterpretado(
            valor_crudo=crudo,
            tipo_logico=tipo,
            sin_dato=False,
            texto=crudo.strip().upper(),
            agregable=False,
        )

    # TEXT/USER/CALCULATED/FILE/LABEL/UNKNOWN: se citan literalmente, salvo los booleanos
    # que viajan como TEXT (`SI`/`NO`), típicos de las preguntas del pie del formulario.
    booleano = parse_bool(valor)
    advertencia = None
    if tipo is TipoLogico.UNKNOWN:
        advertencia = f"TipoDato {tipo_dato!r} no reconocido; se trata como texto."

    return ValorInterpretado(
        valor_crudo=crudo,
        tipo_logico=TipoLogico.BOOL if booleano is not None else tipo,
        sin_dato=False,
        texto=("Sí" if booleano else "No") if booleano is not None else crudo.strip(),
        agregable=False,
        booleano=booleano,
        advertencia=advertencia,
    )


def admite_operacion(tipo_dato: str | None, operacion: str) -> bool:
    """`True` solo si el tipo permite la operación de agregación solicitada."""
    if mapear_tipo_dato(tipo_dato) is not TipoLogico.NUMERIC:
        return False
    return operacion.strip().upper() in OPERACIONES_NUMERICAS


def es_consultable(tipo_dato: str | None) -> bool:
    """`False` para tipos que nunca aportan datos (`LABEL`)."""
    return (tipo_dato or "").strip().upper() not in CAMPOS_NO_CONSULTABLES


def admite_rango(tipo_dato: str | None) -> bool:
    """¿Se puede comparar este campo con `<`, `<=`, `>` o `>=`?

    Solo las **fechas**: comparar por rango un texto (o un valor de lista) no significaría nada
    y devolvería un cero que el usuario leería como «no hay ninguno».
    """
    return mapear_tipo_dato(tipo_dato) is TipoLogico.DATE


def fecha_en_utc(momento: date | datetime) -> datetime:
    """Medianoche de ese día en Lima, expresada en UTC.

    Es el idioma en el que habla la base: los `DATE` del detalle llegan en ISO-8601 **UTC**
    (`2026-07-17T05:00:00.000` = medianoche en Lima). La regla de la zona vive **solo aquí**
    (`parse_fecha` la usa para mostrar y esta función para filtrar), para que lo que se cuenta y
    lo que se muestra coincidan siempre.
    """
    dia = momento.date() if isinstance(momento, datetime) else momento
    return datetime(dia.year, dia.month, dia.day, tzinfo=ZONA_LIMA).astimezone(UTC)


def rango_de_fecha(fecha: date, operador: str) -> tuple[datetime | None, datetime | None]:
    """Traduce «campo OPERADOR fecha» a un rango de instantes UTC `(desde, hasta)`.

    La comparación es por **día completo en hora de Lima**, que es lo que entiende quien pregunta:

    ===================  ================================================
    Expresión            Rango (instantes UTC)
    ===================  ================================================
    ``campo <  D``       antes de la medianoche del día D en Lima
    ``campo <= D``       antes de la medianoche del día **siguiente**
    ``campo >  D``       desde la medianoche del día siguiente
    ``campo >= D``       desde la medianoche del día D
    ===================  ================================================

    Así «vencido hasta antes de hoy» no incluye los que vencen **hoy**, y «hasta hoy inclusive»
    sí: es exactamente la diferencia entre `<` y `<=`. Se devuelven solo los límites que aplican;
    el que sea `None` no acota por ese lado.
    """
    operador = operador.strip()
    if operador == "<":
        return None, fecha_en_utc(fecha)
    if operador == "<=":
        return None, fecha_en_utc(fecha + UN_DIA)
    if operador == ">":
        return fecha_en_utc(fecha + UN_DIA), None
    if operador == ">=":
        return fecha_en_utc(fecha), None
    raise ValueError(f"Operador de rango no reconocido: {operador!r}")
