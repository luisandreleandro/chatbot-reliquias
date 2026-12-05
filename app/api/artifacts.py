"""Descarga de artefactos (T4.3b): `GET /v1/artifacts/{id}`.

El archivo solo lo descarga su dueño, y esa decisión la toma el servidor: el `username` sale del
JWT y la consulta lo lleva en el `WHERE`, así que un identificador de otro usuario se comporta
igual que uno inventado (404). Las tools de la Fase 9 devolverán la URL; aquí ya funciona.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter
from fastapi.responses import FileResponse

from app.api.deps import DependeDeAlmacen

router = APIRouter(prefix="/v1", tags=["artefactos"])


def nombre_de_descarga(titulo: str, ruta: str) -> str:
    """Nombre del archivo en la descarga, sin nada que pueda inyectar cabeceras.

    `FileResponse` se encarga del escapado, pero un título con comillas o saltos de línea no debe
    llegar siquiera a esa capa.
    """
    limpio = "".join(caracter for caracter in titulo if caracter.isalnum() or caracter in " ._-")
    limpio = " ".join(limpio.split()).strip(".")
    return limpio[:100] or ruta.rsplit("/", 1)[-1]


@router.get("/artifacts/{artefacto_id}", summary="Descarga un artefacto propio")
async def descargar(artefacto_id: uuid.UUID, almacen: DependeDeAlmacen) -> FileResponse:
    """Devuelve el contenido del artefacto (404 si no existe, no es del usuario o ha caducado).

    El envío lo hace `FileResponse`, que lee el archivo fuera del bucle de eventos: un PDF de
    varios megas no puede bloquear al resto de usuarios.
    """
    fila, ruta = await almacen.abrir(artefacto_id)

    return FileResponse(
        path=ruta,
        media_type=fila.mime,
        filename=nombre_de_descarga(fila.titulo, fila.ruta),
        headers={"X-Content-Type-Options": "nosniff"},
    )
