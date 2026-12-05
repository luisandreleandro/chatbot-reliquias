"""Almacén de artefactos: el contenido en disco, la propiedad en PostgreSQL (T4.3b).

Una tool que genere un gráfico o un CSV no puede devolverle los bytes al modelo: entrega un
**artefacto** (identificador + URL) y el contenido se descarga aparte con `GET /v1/artifacts/{id}`.
Este módulo se ocupa de eso:

- el archivo se escribe en `ARTIFACTS_DIR` con un **nombre generado** (nunca uno que venga del
  modelo o del usuario), así que no hay forma de escribir fuera del directorio;
- en PostgreSQL se guarda **de quién es**, para que la descarga no pueda servir a otro usuario ni
  adivinar identificadores (`NoEncontrado` en los dos casos: no se distingue «no existe» de
  «no es tuyo»);
- `expira_en` permite caducar el artefacto y `purgar_expirados` borra filas **y** archivos.

Aquí no se generan artefactos: eso es la Fase 9. Esto es la base que deja `GET /v1/artifacts/{id}`
funcionando desde ya (T4.3b).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import structlog
from sqlalchemy import CursorResult, delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.core.errors import ErrorDependencia, NoEncontrado
from app.db.models import Artefacto as FilaArtefacto
from app.tools.base import Artefacto

_registro = structlog.get_logger("app.artifacts")

#: Extensiones que se aceptan, por tipo MIME. Todo lo demás se guarda como binario.
EXTENSIONES: dict[str, str] = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/svg+xml": ".svg",
    "application/pdf": ".pdf",
    "application/json": ".json",
    "text/csv": ".csv",
    "text/plain": ".txt",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
}

MENSAJE_NO_ENCONTRADO = "Ese archivo no existe o ya no está disponible."
MENSAJE_SIN_ESPACIO = "No se pudo guardar el archivo generado."


def extension_de(mime: str) -> str:
    """Extensión para un tipo MIME (`.bin` si no está en la lista)."""
    return EXTENSIONES.get(mime.split(";")[0].strip().lower(), ".bin")


def url_de(artefacto_id: uuid.UUID | str) -> str:
    """URL de descarga de un artefacto (la que se le devuelve al cliente)."""
    return f"/v1/artifacts/{artefacto_id}"


def ruta_de(settings: Settings, nombre: str) -> Path | None:
    """Ruta absoluta del archivo dentro de `ARTIFACTS_DIR`, o `None` si se saldría del directorio.

    El nombre lo genera este módulo, pero la comprobación se mantiene porque `ruta` es un dato que
    viene de la base: una fila manipulada no puede convertirse en una lectura (ni en un borrado)
    arbitrario del disco (`../…`, rutas absolutas). Vive aquí, y no en cada llamante, para que la
    comprobación sea **una sola** —la usan la descarga y la tarea de limpieza—.
    """
    base = Path(settings.artifacts_dir).resolve()
    candidata = (base / Path(nombre).name).resolve()
    if candidata.parent != base:
        _registro.error("artefacto_ruta_invalida", nombre=nombre)
        return None
    return candidata


class AlmacenDeArtefactos:
    """Artefactos de **un** usuario, atados a su sesión de PostgreSQL."""

    def __init__(self, sesion: AsyncSession, settings: Settings, *, username: str) -> None:
        self.sesion = sesion
        self.settings = settings
        self.username = username

    # ------------------------------------------------------------------ escribir

    async def guardar(
        self,
        contenido: bytes,
        *,
        kind: str,
        mime: str,
        titulo: str = "",
        conversacion_id: uuid.UUID | None = None,
        meta: dict[str, Any] | None = None,
        ttl_horas: int | None = None,
    ) -> Artefacto:
        """Escribe el contenido en disco y registra de quién es. Devuelve el artefacto.

        Se escribe primero el archivo y después la fila: si falla el disco no queda una fila
        apuntando a un archivo inexistente (la descarga de un artefacto roto da un error claro).
        """
        artefacto_id = uuid.uuid4()
        nombre = f"{artefacto_id.hex}{extension_de(mime)}"
        ruta = self._ruta(nombre)

        try:
            self.settings.artifacts_dir.mkdir(parents=True, exist_ok=True)
            ruta.write_bytes(contenido)
        except OSError as exc:
            _registro.error("artefacto_no_escrito", error=type(exc).__name__)
            raise ErrorDependencia(MENSAJE_SIN_ESPACIO) from exc

        horas = int(ttl_horas if ttl_horas is not None else self.settings.artifact_ttl_hours)
        expira = datetime.now(UTC) + timedelta(hours=max(1, horas)) if horas else None

        fila = FilaArtefacto(
            id=artefacto_id,
            username=self.username,
            conversacion_id=conversacion_id,
            kind=kind,
            mime=mime,
            titulo=titulo[:200],
            ruta=nombre,
            bytes=len(contenido),
            meta=dict(meta or {}),
            expira_en=expira,
        )
        self.sesion.add(fila)
        await self.sesion.flush()
        _registro.info(
            "artefacto_guardado",
            artefacto_id=str(artefacto_id),
            kind=kind,
            bytes=len(contenido),
            username=self.username,
        )
        return Artefacto(
            kind=kind,
            mime=mime,
            titulo=titulo,
            id=str(artefacto_id),
            url=url_de(artefacto_id),
            meta={"bytes": len(contenido)},
        )

    # ------------------------------------------------------------------ leer

    async def abrir(self, artefacto_id: uuid.UUID | str) -> tuple[FilaArtefacto, Path]:
        """Fila y ruta en disco del artefacto, listo para descargar.

        Lanza `NoEncontrado` si no es del usuario, si no existe, si ha caducado o si el archivo ya
        no está. En los cuatro casos la respuesta es la misma: el cliente no aprende nada.
        """
        identificador = _uuid(artefacto_id)
        if identificador is None:
            raise NoEncontrado(MENSAJE_NO_ENCONTRADO)

        fila = await self.sesion.scalar(
            select(FilaArtefacto).where(
                FilaArtefacto.id == identificador, FilaArtefacto.username == self.username
            )
        )
        if fila is None or _caducado(fila.expira_en):
            raise NoEncontrado(MENSAJE_NO_ENCONTRADO)

        ruta = self._ruta(fila.ruta)
        if not ruta.is_file():
            _registro.warning("artefacto_sin_archivo", artefacto_id=str(identificador))
            raise NoEncontrado(MENSAJE_NO_ENCONTRADO)
        return fila, ruta

    # ------------------------------------------------------------------ interno

    def _ruta(self, nombre: str) -> Path:
        """Ruta absoluta del archivo, comprobando que **no** se sale del directorio."""
        candidata = ruta_de(self.settings, nombre)
        if candidata is None:
            raise NoEncontrado(MENSAJE_NO_ENCONTRADO)
        return candidata


def _uuid(valor: uuid.UUID | str) -> uuid.UUID | None:
    """Identificador válido, o `None` (un id mal formado no puede llegar a la consulta)."""
    if isinstance(valor, uuid.UUID):
        return valor
    try:
        return uuid.UUID(str(valor))
    except ValueError:
        return None


def _caducado(expira_en: datetime | None) -> bool:
    """¿El artefacto ya no está vigente?"""
    if expira_en is None:
        return False
    momento = expira_en if expira_en.tzinfo else expira_en.replace(tzinfo=UTC)
    return momento <= datetime.now(UTC)


async def expirados(sesion: AsyncSession, *, ahora: datetime | None = None) -> list[Path]:
    """Borra las filas caducadas y devuelve las rutas de los archivos a eliminar.

    Devuelve las rutas en lugar de borrarlas para que la tarea de limpieza pueda hacerlo fuera de
    la transacción (y con el directorio que corresponda al proceso).
    """
    limite = ahora or datetime.now(UTC)
    filas = (
        await sesion.execute(
            select(FilaArtefacto).where(
                FilaArtefacto.expira_en.is_not(None), FilaArtefacto.expira_en <= limite
            )
        )
    ).scalars()
    rutas = [Path(fila.ruta) for fila in filas]

    resultado = await sesion.execute(
        delete(FilaArtefacto).where(
            FilaArtefacto.expira_en.is_not(None), FilaArtefacto.expira_en <= limite
        )
    )
    borradas = int(resultado.rowcount) if isinstance(resultado, CursorResult) else 0
    if borradas:
        _registro.info("artefactos_purgados", filas=borradas)
    return rutas
