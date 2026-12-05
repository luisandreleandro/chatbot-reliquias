"""Contexto de negocio por formulario (T10.1, RF-25/RF-26/D78)

Revision ID: 0003
Revises: 0002
Create Date: 2026-09-30

Dos tablas nuevas:

* `contexto_formulario` — vocabulario (`sinonimo`, `termino`) y reglas de negocio (`regla`,
  `asuncion`) **de un formulario**. Nació de la prueba de humo T9.11 (D76): el motor es genérico y
  lo que fallaba era el vocabulario, que vivía en código sin distinguir formulario.
* `contexto_formulario_historial` — quién cambió qué y cuándo (RF-26). Es un dato **compartido**:
  un cambio afecta a todos los usuarios de ese formulario, así que se audita.

**Sin clave foránea en el historial, a propósito:** es un registro de auditoría y tiene que
sobrevivir al borrado de la entrada que documenta.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# Identificadores de la revisión (los usa Alembic).
revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "contexto_formulario",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("cod_form", sa.Integer(), nullable=False),
        sa.Column("tipo", sa.String(length=16), nullable=False),
        sa.Column("clave", sa.Text(), nullable=False),
        sa.Column("valor", sa.Text(), nullable=False),
        sa.Column("campo", sa.Text(), nullable=True),
        sa.Column("prioridad", sa.SmallInteger(), nullable=False, server_default=sa.text("100")),
        sa.Column("activo", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("creado_por", sa.Text(), nullable=False),
        sa.Column(
            "creado_en", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("actualizado_por", sa.Text(), nullable=True),
        sa.Column("actualizado_en", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint(
            "cod_form", "tipo", "clave", name="uq_contexto_formulario_cod_form_tipo_clave"
        ),
    )
    op.create_index(
        "ix_contexto_formulario_cod_form_activo",
        "contexto_formulario",
        ["cod_form", "activo", "prioridad"],
    )

    op.create_table(
        "contexto_formulario_historial",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column("cod_form", sa.Integer(), nullable=False),
        sa.Column("contexto_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("operacion", sa.String(length=16), nullable=False),
        sa.Column("antes", postgresql.JSONB(), nullable=True),
        sa.Column("despues", postgresql.JSONB(), nullable=True),
        sa.Column("username", sa.Text(), nullable=False),
        sa.Column(
            "creado_en", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index(
        "ix_contexto_historial_contexto_id",
        "contexto_formulario_historial",
        ["contexto_id", "creado_en"],
    )
    op.create_index(
        "ix_contexto_historial_cod_form_creado_en",
        "contexto_formulario_historial",
        ["cod_form", "creado_en"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_contexto_historial_cod_form_creado_en", table_name="contexto_formulario_historial"
    )
    op.drop_index("ix_contexto_historial_contexto_id", table_name="contexto_formulario_historial")
    op.drop_table("contexto_formulario_historial")
    op.drop_index("ix_contexto_formulario_cod_form_activo", table_name="contexto_formulario")
    op.drop_table("contexto_formulario")
