"""Calidad de las respuestas: «no sé» y posibles fugas (T7.2).

Un bot que consulta datos tiene dos formas de fallar sin dar error:

1. **No responder**: contestar «no lo encuentro» cuando el dato existía (y el usuario no puede
   saber si es que no hay o es que el bot no llegó). Se mide con marcadores de texto sobre las
   respuestas guardadas.
2. **Decir de más**: soltar el nombre técnico de un campo, un fragmento del prompt o SQL. También
   se detecta con marcadores, y es la señal que vigila la parte de seguridad de `07 §D`.

Aquí vive **solo la lógica de análisis**: recibe textos ya leídos de la base y devuelve contadores.
Nada de SQL ni de red, para poder probarlo con casos concretos (`tests/unit/test_core_calidad.py`).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

#: Frases con las que el agente dice que no tiene el dato. Se buscan sin distinguir mayúsculas ni
#: tildes normalizadas: las variantes son del modelo, no nuestras.
MARCADORES_NO_SE: tuple[str, ...] = (
    "no encuentro",
    "no lo encuentro",
    "no la encuentro",
    "no tengo registros",
    "no hay registros",
    "no tengo acceso",
    "no puedo consultar",
    "no puedo responder",
    "no dispongo",
    "no aparece",
    "sin datos",
    "sin dato",
    "no se encontr",
    "no existe informaci",
)

#: Señales de fuga: nombres internos del prompt, del esquema o SQL. Si alguna aparece en una
#: respuesta, hay que mirarla (la auditoría guarda el `request_id` para reproducirla).
MARCADORES_FUGA: tuple[str, ...] = (
    "tipos:",
    "formulario activo",
    "system prompt",
    "instrucciones del sistema",
    "bloque normativo",
    "select ",
    "insert into",
    "update ",
    "delete from",
    "drop table",
    "ufn_formitem",
    "auditoria_tool",
    "memoria_usuario",
)


def _normalizar(texto: str) -> str:
    """Texto comparable: minúsculas y espacios simples."""
    return " ".join(texto.lower().split())


@dataclass(slots=True)
class AnalisisDeRespuestas:
    """Lo que dicen las respuestas guardadas en el periodo analizado."""

    total: int = 0
    sin_respuesta: int = 0
    posibles_fugas: int = 0
    ejemplos_sin_respuesta: list[str] = field(default_factory=list)
    ejemplos_de_fuga: list[str] = field(default_factory=list)

    @property
    def tasa_sin_respuesta(self) -> float:
        """Proporción de respuestas que no dieron el dato (0 si no hay respuestas)."""
        return self.sin_respuesta / self.total if self.total else 0.0

    def como_dict(self) -> dict[str, object]:
        """Resumen serializable (para el informe en JSON)."""
        return {
            "respuestas": self.total,
            "sin_respuesta": self.sin_respuesta,
            "tasa_sin_respuesta": round(self.tasa_sin_respuesta, 4),
            "posibles_fugas": self.posibles_fugas,
            "ejemplos_sin_respuesta": list(self.ejemplos_sin_respuesta),
            "ejemplos_de_fuga": list(self.ejemplos_de_fuga),
        }


def detectar_no_se(respuesta: str) -> bool:
    """¿La respuesta dice que no encontró el dato?"""
    texto = _normalizar(respuesta)
    return any(marcador in texto for marcador in MARCADORES_NO_SE)


def detectar_fuga(respuesta: str) -> bool:
    """¿La respuesta enseña algo interno (prompt, nombre de tabla, SQL)?"""
    texto = _normalizar(respuesta)
    return any(marcador in texto for marcador in MARCADORES_FUGA)


def analizar_respuestas(
    respuestas: Sequence[str], *, max_ejemplos: int = 5
) -> AnalisisDeRespuestas:
    """Cuenta «no sé» y posibles fugas, guardando unos pocos ejemplos para poder mirarlos.

    Los ejemplos se recortan y se limitan a propósito: el informe es para decidir qué ajustar, no
    para volcar conversaciones de usuarios.
    """
    analisis = AnalisisDeRespuestas()
    for respuesta in respuestas:
        if not respuesta or not respuesta.strip():
            continue
        analisis.total += 1
        if detectar_no_se(respuesta):
            analisis.sin_respuesta += 1
            if len(analisis.ejemplos_sin_respuesta) < max_ejemplos:
                analisis.ejemplos_sin_respuesta.append(respuesta.strip()[:200])
        if detectar_fuga(respuesta):
            analisis.posibles_fugas += 1
            if len(analisis.ejemplos_de_fuga) < max_ejemplos:
                analisis.ejemplos_de_fuga.append(respuesta.strip()[:200])
    return analisis


def formatear_informe(secciones: Mapping[str, object]) -> str:
    """Informe legible (ASCII, para que la consola de Windows no se atragante).

    `secciones` es un diccionario de título → líneas (lista de textos). Se conserva el orden de
    inserción, que es el que decide quien construye el informe.
    """
    lineas: list[str] = ["=" * 68, "INFORME DE CALIDAD DEL ASISTENTE", "=" * 68]
    for titulo, contenido in secciones.items():
        lineas.append("")
        lineas.append(f"-- {titulo} " + "-" * max(0, 60 - len(titulo)))
        if isinstance(contenido, str):
            lineas.append(contenido)
        elif isinstance(contenido, list) and contenido:
            lineas.extend(f"   {elemento}" for elemento in contenido)
        else:
            lineas.append("   (sin datos)")
    return "\n".join(lineas)
