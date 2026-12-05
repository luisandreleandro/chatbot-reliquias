"""Acceso a la **cabecera** de los registros (`UFN_FORMITEM`).

Una fila por registro: estado, anulado, finalizado, creador, fechas, área y empresa.
La seguridad por registro la aplica la función con el `username` recibido
(`docs/03_DATOS_SQL.md §2.1`, `docs/09_DICCIONARIO_DATOS.md §2`).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from sqlalchemy import Engine

from app.catalog.datatypes import parse_bool
from app.db.mssql import run_query

# `WHERE 1 = 1` permite encadenar filtros opcionales sin construir SQL dinámico.
_FILTROS = """
      AND (:estado IS NULL OR Estado = :estado)
      AND (:anulado IS NULL OR Anulado = :anulado)
      AND (:finalizado IS NULL OR Finalizado = :finalizado)
      AND (:creador IS NULL OR UsuarioCreador = :creador)
      AND (:desde IS NULL OR FechaRegistro >= :desde)
      AND (:hasta IS NULL OR FechaRegistro < DATEADD(DAY, 1, :hasta))
"""

_CAMPOS = """
SELECT CodItem, Correlativo, Formulario, FechaRegistro, UsuarioCreador, UsuarioActualizador,
       Estado, Comentarios, Anulado, Finalizado, CodArea, CodEmpresa
FROM dbo.UFN_FORMITEM(:cod_form, :username)
WHERE 1 = 1
"""

RESUMEN = f"""
SELECT COUNT(*) AS total,
       SUM(CASE WHEN Anulado = 'SI' THEN 1 ELSE 0 END)    AS anulados,
       SUM(CASE WHEN Finalizado = 'SI' THEN 1 ELSE 0 END) AS finalizados
FROM dbo.UFN_FORMITEM(:cod_form, :username)
WHERE 1 = 1
{_FILTROS}
"""

DESGLOSE_POR_ESTADO = f"""
SELECT Estado, COUNT(*) AS n
FROM dbo.UFN_FORMITEM(:cod_form, :username)
WHERE 1 = 1
{_FILTROS}
GROUP BY Estado
ORDER BY n DESC, Estado
"""

LISTAR = f"""
SELECT TOP (:limite) CodItem, Correlativo, Formulario, FechaRegistro, UsuarioCreador,
       UsuarioActualizador, Estado, Comentarios, Anulado, Finalizado, CodArea, CodEmpresa
FROM dbo.UFN_FORMITEM(:cod_form, :username)
WHERE 1 = 1
{_FILTROS}
-- El sentido lo elige el parametro del orden (0 = mas recientes primero) con un `CASE`, igual que
-- en `EXTREMO_NUMERICO`: nunca se concatena SQL (RF-2). Cuando un `CASE` no aplica queda NULL en
-- todas las filas, asi que ese criterio no ordena y decide el siguiente. Ojo: los nombres de los
-- parametros NO pueden aparecer en estos comentarios (SQLAlchemy los cuenta y el driver no).
ORDER BY CASE WHEN :ascendente = 1 THEN FechaRegistro END ASC,
         CASE WHEN :ascendente = 0 THEN FechaRegistro END DESC,
         Correlativo
"""

POR_CORRELATIVO = f"""
{_CAMPOS}
  AND Correlativo = :correlativo
"""


#: Sentidos admitidos del listado de registros (los mismos nombres que ve el agente).
ORDEN_DESCENDENTE = "fecha_desc"
ORDEN_ASCENDENTE = "fecha_asc"


@dataclass(frozen=True, slots=True)
class FiltroRegistros:
    """Filtros opcionales sobre la cabecera (`None` = sin filtrar)."""

    estado: str | None = None
    anulado: bool | None = None
    finalizado: bool | None = None
    creador: str | None = None
    desde: date | None = None
    hasta: date | None = None

    def como_parametros(self) -> dict[str, Any]:
        """Traduce los filtros a parámetros SQL (`SI`/`NO` para los booleanos)."""
        return {
            "estado": self.estado,
            "anulado": None if self.anulado is None else ("SI" if self.anulado else "NO"),
            "finalizado": None if self.finalizado is None else ("SI" if self.finalizado else "NO"),
            "creador": self.creador,
            "desde": self.desde,
            "hasta": self.hasta,
        }


def _texto_opcional(valor: object) -> str | None:
    """Normaliza `Comentarios`: `NULL`, vacío o el literal `'NULL'` ⇒ `None`."""
    if valor is None:
        return None
    texto = str(valor).strip()
    return None if not texto or texto.upper() == "NULL" else texto


@dataclass(frozen=True, slots=True)
class RegistroCabecera:
    """Cabecera de un registro."""

    cod_item: int
    correlativo: str
    formulario: str
    estado: str
    usuario_creador: str
    usuario_actualizador: str | None
    fecha_registro: datetime | None
    comentarios: str | None
    anulado: bool | None
    finalizado: bool | None
    cod_area: int | None
    cod_empresa: int | None

    @classmethod
    def desde_fila(cls, fila: Mapping[str, Any]) -> RegistroCabecera:
        """Construye el registro a partir de una fila de la función."""
        return cls(
            cod_item=int(fila["CodItem"]),
            correlativo=str(fila["Correlativo"]),
            formulario=str(fila["Formulario"] or ""),
            estado=str(fila["Estado"] or ""),
            usuario_creador=str(fila["UsuarioCreador"] or ""),
            usuario_actualizador=_texto_opcional(fila["UsuarioActualizador"]),
            fecha_registro=fila["FechaRegistro"],
            comentarios=_texto_opcional(fila["Comentarios"]),
            anulado=parse_bool(fila["Anulado"]),
            finalizado=parse_bool(fila["Finalizado"]),
            cod_area=fila["CodArea"],
            cod_empresa=fila["CodEmpresa"],
        )

    def descripcion_estado(self) -> str:
        """Frase en lenguaje natural con estado, anulación y finalización."""
        partes = [f"estado: {self.estado.lower() if self.estado else 'desconocido'}"]
        if self.anulado:
            partes.append("anulado")
        else:
            partes.append("no anulado")
        partes.append("finalizado" if self.finalizado else "no finalizado")
        return ", ".join(partes)


@dataclass(frozen=True, slots=True)
class ResumenRegistros:
    """Conteo de registros y su desglose (RF-17: nunca se ocultan los anulados)."""

    total: int
    anulados: int
    finalizados: int
    por_estado: dict[str, int] = field(default_factory=dict)

    def como_dato(self) -> dict[str, Any]:
        """Representación para el LLM."""
        return {
            "total": self.total,
            "anulados": self.anulados,
            "finalizados": self.finalizados,
            "por_estado": self.por_estado,
        }


def contar_registros(
    cod_form: int,
    username: str,
    filtro: FiltroRegistros | None = None,
    *,
    engine: Engine | None = None,
) -> ResumenRegistros:
    """Cuenta registros visibles del formulario, con desglose de anulados y finalizados."""
    parametros: dict[str, Any] = {"cod_form": cod_form, "username": username}
    parametros.update((filtro or FiltroRegistros()).como_parametros())

    filas = run_query(RESUMEN, parametros, engine=engine)
    total = int(filas[0]["total"] or 0) if filas else 0

    desglose: dict[str, int] = {}
    if total:
        for fila in run_query(DESGLOSE_POR_ESTADO, parametros, engine=engine):
            desglose[str(fila["Estado"] or "")] = int(fila["n"] or 0)

    return ResumenRegistros(
        total=total,
        anulados=int(filas[0]["anulados"] or 0) if filas else 0,
        finalizados=int(filas[0]["finalizados"] or 0) if filas else 0,
        por_estado=desglose,
    )


def obtener_registro(
    cod_form: int,
    username: str,
    correlativo: str,
    *,
    engine: Engine | None = None,
) -> RegistroCabecera | None:
    """Devuelve la cabecera de un registro, o `None` si no existe o no es visible."""
    filas = run_query(
        POR_CORRELATIVO,
        {"cod_form": cod_form, "username": username, "correlativo": correlativo},
        engine=engine,
    )
    return RegistroCabecera.desde_fila(filas[0]) if filas else None


def listar_registros(
    cod_form: int,
    username: str,
    filtro: FiltroRegistros | None = None,
    limite: int = 20,
    *,
    orden: str = ORDEN_DESCENDENTE,
    engine: Engine | None = None,
) -> list[RegistroCabecera]:
    """Lista registros visibles, más recientes primero salvo que se pida `fecha_asc`.

    `orden` llegó **declarado y sin usar** a la tool (T9.15): `listar_registros` aceptaba
    `fecha_asc`, la base ordenaba siempre descendente, y el agente lo usaba para «el primer
    registro» recibiendo el **último**. Aquí el sentido se traduce a `:ascendente`, que el SQL
    aplica con un `CASE`.
    """
    parametros: dict[str, Any] = {
        "cod_form": cod_form,
        "username": username,
        "limite": limite,
        "ascendente": 1 if str(orden).strip().lower() == ORDEN_ASCENDENTE else 0,
    }
    parametros.update((filtro or FiltroRegistros()).como_parametros())

    return [
        RegistroCabecera.desde_fila(fila) for fila in run_query(LISTAR, parametros, engine=engine)
    ]
