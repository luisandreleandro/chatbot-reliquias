"""Esquema inicial del estado del bot (conversaciones, memoria, auditoría y artefactos)

Revision ID: 0001
Revises:
Create Date: 2026-09-29

Cubre `docs/02_DISENO.md §7`. Incluye la extensión `pg_trgm` porque el índice GIN de
`memoria_usuario.texto` la necesita (búsqueda difusa cuando Qdrant no responde, D14).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# Identificadores de la revisión (los usa Alembic).
revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")

    op.create_table(
        "conversacion",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("username", sa.Text(), nullable=False),
        sa.Column("cod_form_defecto", sa.Integer(), nullable=True),
        sa.Column(
            "estado", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        sa.Column("resumen", sa.Text(), nullable=True),
        sa.Column("cerrada", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "creada_en", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "actualizada_en",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_conversacion_username_creada_en", "conversacion", ["username", "creada_en"]
    )

    op.create_table(
        "mensaje",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("conversacion_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("rol", sa.String(length=16), nullable=False),
        sa.Column("contenido", sa.Text(), nullable=False),
        sa.Column(
            "creado_en", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("tokens_prompt", sa.Integer(), nullable=True),
        sa.Column("tokens_completion", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["conversacion_id"], ["conversacion.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_mensaje_conversacion_creado_en", "mensaje", ["conversacion_id", "creado_en"]
    )

    op.create_table(
        "memoria_usuario",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("username", sa.Text(), nullable=False),
        sa.Column("tipo", sa.String(length=32), nullable=False),
        sa.Column("texto", sa.Text(), nullable=False),
        sa.Column("importancia", sa.SmallInteger(), server_default=sa.text("1"), nullable=False),
        sa.Column("origen", sa.String(length=32), nullable=False),
        sa.Column("conversacion_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("vector_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "creada_en", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "actualizada_en",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expira_en", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["conversacion_id"], ["conversacion.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_memoria_usuario_username_tipo", "memoria_usuario", ["username", "tipo"]
    )
    op.create_index(
        "ix_memoria_usuario_username_creada_en", "memoria_usuario", ["username", "creada_en"]
    )
    op.create_index(
        "ix_memoria_usuario_texto_trgm",
        "memoria_usuario",
        ["texto"],
        postgresql_using="gin",
        postgresql_ops={"texto": "gin_trgm_ops"},
    )

    op.create_table(
        "artefacto",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("username", sa.Text(), nullable=False),
        sa.Column("conversacion_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("mime", sa.String(length=128), nullable=False),
        sa.Column("titulo", sa.Text(), nullable=False),
        sa.Column("ruta", sa.Text(), nullable=False),
        sa.Column("bytes", sa.Integer(), nullable=True),
        sa.Column(
            "meta", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        sa.Column(
            "creado_en", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("expira_en", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["conversacion_id"], ["conversacion.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_artefacto_username_creado_en", "artefacto", ["username", "creado_en"])

    op.create_table(
        "auditoria_tool",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("request_id", sa.String(length=64), nullable=False),
        sa.Column("conversacion_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("username", sa.Text(), nullable=False),
        sa.Column("tool", sa.String(length=64), nullable=False),
        sa.Column(
            "parametros",
            postgresql.JSONB(),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("filas", sa.Integer(), nullable=True),
        sa.Column("ms", sa.Integer(), nullable=True),
        sa.Column("ok", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "creado_en", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.ForeignKeyConstraint(["conversacion_id"], ["conversacion.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_auditoria_tool_username_creado_en", "auditoria_tool", ["username", "creado_en"]
    )

    op.create_table(
        "feedback",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("mensaje_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("username", sa.Text(), nullable=False),
        sa.Column("rating", sa.SmallInteger(), nullable=False),
        sa.Column("comentario", sa.Text(), nullable=True),
        sa.Column(
            "creado_en", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.ForeignKeyConstraint(["mensaje_id"], ["mensaje.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_feedback_username_creado_en", "feedback", ["username", "creado_en"])


def downgrade() -> None:
    op.drop_index("ix_feedback_username_creado_en", table_name="feedback")
    op.drop_table("feedback")
    op.drop_index("ix_auditoria_tool_username_creado_en", table_name="auditoria_tool")
    op.drop_table("auditoria_tool")
    op.drop_index("ix_artefacto_username_creado_en", table_name="artefacto")
    op.drop_table("artefacto")
    op.drop_index("ix_memoria_usuario_texto_trgm", table_name="memoria_usuario")
    op.drop_index("ix_memoria_usuario_username_creada_en", table_name="memoria_usuario")
    op.drop_index("ix_memoria_usuario_username_tipo", table_name="memoria_usuario")
    op.drop_table("memoria_usuario")
    op.drop_index("ix_mensaje_conversacion_creado_en", table_name="mensaje")
    op.drop_table("mensaje")
    op.drop_index("ix_conversacion_username_creada_en", table_name="conversacion")
    op.drop_table("conversacion")
