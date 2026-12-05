"""Contrato del esquema PostgreSQL (`docs/02_DISENO.md §7`).

Estas pruebas **no** necesitan base de datos: comprueban que los modelos declaran lo que dice el
diseño. Que la migración coincida con los modelos se verifica con `alembic check` y en
`tests/integration/test_pg_migrations.py`.
"""

from __future__ import annotations

import pytest
from sqlalchemy import BigInteger, DateTime, Index, SmallInteger, Text
from sqlalchemy.dialects.postgresql import JSONB

from app.db import models

TABLAS_ESPERADAS = (
    "conversacion",
    "mensaje",
    "memoria_usuario",
    "artefacto",
    "auditoria_tool",
    "feedback",
    "contexto_formulario",
    "contexto_formulario_historial",
)


def _columnas(tabla: str) -> set[str]:
    return set(models.Base.metadata.tables[tabla].columns.keys())


def _indices(tabla: str) -> dict[str, Index]:
    return {
        indice.name: indice
        for indice in models.Base.metadata.tables[tabla].indexes
        if indice.name is not None
    }


class TestTablas:
    """Nombres y columnas tal como los espera el resto de la Fase 4."""

    def test_estan_las_tablas_del_diseno(self) -> None:
        assert set(models.Base.metadata.tables) == set(TABLAS_ESPERADAS)
        assert models.TABLAS == TABLAS_ESPERADAS

    def test_conversacion(self) -> None:
        tabla = models.Base.metadata.tables["conversacion"]

        assert _columnas("conversacion") == {
            "id",
            "username",
            "cod_form_defecto",
            "estado",
            "resumen",
            "cerrada",
            "creada_en",
            "actualizada_en",
        }
        assert isinstance(tabla.c.estado.type, JSONB), "el estado de trabajo es JSON"
        assert tabla.c.cod_form_defecto.nullable is True, "el formulario por defecto es opcional"
        assert tabla.c.username.nullable is False
        assert isinstance(tabla.c.creada_en.type, DateTime)
        assert tabla.c.creada_en.type.timezone is True, "siempre con zona horaria"
        assert "ix_conversacion_username_creada_en" in _indices("conversacion")

    def test_mensaje_cuelga_de_la_conversacion(self) -> None:
        tabla = models.Base.metadata.tables["mensaje"]

        assert _columnas("mensaje") == {
            "id",
            "secuencia",
            "conversacion_id",
            "rol",
            "contenido",
            "creado_en",
            "tokens_prompt",
            "tokens_completion",
        }
        clave = next(iter(tabla.c.conversacion_id.foreign_keys))
        assert clave.column.table.name == "conversacion"
        assert clave.ondelete == "CASCADE", "al borrar la sesión se van sus mensajes"
        assert "ix_mensaje_conversacion_creado_en" in _indices("mensaje")
        # `secuencia` ordena el historial: con `now()` de la transacción, `creado_en` empata.
        assert isinstance(tabla.c.secuencia.type, BigInteger)
        assert "ix_mensaje_secuencia" in _indices("mensaje")

    def test_memoria_usuario_tiene_indice_trigram(self) -> None:
        tabla = models.Base.metadata.tables["memoria_usuario"]

        assert _columnas("memoria_usuario") == {
            "id",
            "username",
            "tipo",
            "texto",
            "importancia",
            "origen",
            "conversacion_id",
            "vector_id",
            "creada_en",
            "actualizada_en",
            "expira_en",
        }
        assert isinstance(tabla.c.importancia.type, SmallInteger)
        assert isinstance(tabla.c.texto.type, Text)
        indices = _indices("memoria_usuario")
        assert {"ix_memoria_usuario_username_tipo", "ix_memoria_usuario_texto_trgm"} <= set(indices)
        trigram = indices["ix_memoria_usuario_texto_trgm"]
        assert trigram.dialect_options["postgresql"]["using"] == "gin"
        assert trigram.dialect_options["postgresql"]["ops"] == {"texto": "gin_trgm_ops"}

    def test_auditoria_tool_es_append_only_y_numerada(self) -> None:
        tabla = models.Base.metadata.tables["auditoria_tool"]

        assert _columnas("auditoria_tool") == {
            "id",
            "request_id",
            "conversacion_id",
            "username",
            "tool",
            "parametros",
            "filas",
            "ms",
            "ok",
            "error",
            "creado_en",
        }
        assert isinstance(tabla.c.id.type, BigInteger), "bigserial: crece sin límite"
        assert tabla.c.id.autoincrement is True
        assert isinstance(tabla.c.parametros.type, JSONB)

    def test_artefacto_y_feedback(self) -> None:
        assert _columnas("artefacto") == {
            "id",
            "username",
            "conversacion_id",
            "kind",
            "mime",
            "titulo",
            "ruta",
            "bytes",
            "meta",
            "creado_en",
            "expira_en",
        }
        assert _columnas("feedback") == {
            "id",
            "mensaje_id",
            "username",
            "rating",
            "comentario",
            "creado_en",
        }
        feedback = models.Base.metadata.tables["feedback"]
        clave = next(iter(feedback.c.mensaje_id.foreign_keys))
        assert clave.ondelete == "CASCADE"
        assert isinstance(feedback.c.rating.type, SmallInteger)


class TestAislamientoPorUsuario:
    """RF-24: todo lo que se guarda de un usuario se filtra por `username`."""

    @pytest.mark.parametrize(
        "tabla", ["conversacion", "memoria_usuario", "artefacto", "auditoria_tool", "feedback"]
    )
    def test_toda_tabla_con_datos_de_usuario_lleva_username(self, tabla: str) -> None:
        columna = models.Base.metadata.tables[tabla].c.username

        assert columna.nullable is False

    def test_los_tipos_de_memoria_estan_acotados(self) -> None:
        """El extractor debe producir uno de estos tipos (D14)."""
        assert models.TIPOS_DE_MEMORIA == (
            "preferencia",
            "alias",
            "hecho",
            "resumen",
            "consulta_frecuente",
        )
        assert models.ROLES_DE_MENSAJE == ("system", "user", "assistant", "tool")
