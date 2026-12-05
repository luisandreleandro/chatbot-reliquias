"""Endpoints de acceso e identidad (Fase 2).

`GET /v1/me` permite comprobar **manualmente** que el JWT se valida y que el usuario tiene
acceso al bot, y devuelve los formularios que puede consultar.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from app.api.deps import DependeDeContexto
from app.catalog import service

router = APIRouter(prefix="/v1", tags=["acceso"])


@router.get("/me", summary="Usuario autenticado y formularios habilitados")
def me(contexto: DependeDeContexto) -> dict[str, Any]:
    """Devuelve la identidad efectiva del token y su alcance.

    Útil para diagnóstico: si responde 403, el usuario no tiene `cUsaChatbot='1'`.
    """
    return {
        "username": contexto.username,
        "es_aprobador": contexto.es_aprobador,
        "es_admin": contexto.es_admin,
        "formularios": [
            {
                "cod_form": formulario.cod_form,
                "nombre": formulario.nombre,
                "prefijo": formulario.prefijo,
            }
            for formulario in contexto.formularios
        ],
    }


@router.get("/formularios/{cod_form}/campos", summary="Campos del formulario (diagnóstico)")
def campos(cod_form: int, contexto: DependeDeContexto) -> dict[str, Any]:
    """Lista los campos del formulario habilitado, con su etiqueta, tipo y lista de valores."""
    contexto.exigir_acceso(cod_form)
    campos_del_formulario = service.campos_de_formulario(cod_form, contexto.username)

    return {
        "cod_form": cod_form,
        "total": len(campos_del_formulario),
        "campos": [
            {
                "nombre_campo": campo.nombre_campo,
                "etiqueta": campo.etiqueta,
                "tipo": campo.tipo_dato,
                "grupo": campo.grupo,
                "posicion": campo.posicion,
                "tiene_lista": campo.tiene_lista,
                "valores_lista": [
                    {"codigo": valor.codigo, "mostrado": valor.mostrado}
                    for valor in service.valores_de_lista_de_campo(
                        cod_form, contexto.username, campo.nombre_campo
                    )
                ]
                if campo.tiene_lista
                else [],
            }
            for campo in campos_del_formulario
        ],
    }
