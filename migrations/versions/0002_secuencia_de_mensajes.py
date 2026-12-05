"""Secuencia de los mensajes para garantizar el orden del historial

Revision ID: 0002
Revises: 0001
Create Date: 2026-09-29

`creado_en` no sirve para ordenar: dentro de una transacción `now()` devuelve la hora de inicio,
así que los mensajes de un mismo turno comparten marca de tiempo y el historial salía en orden
aleatorio (y `resumir_hasta` borraba los equivocados). La columna `secuencia` es una identidad
monótona que ordena siempre igual.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# Identificadores de la revisión (los usa Alembic).
revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "mensaje",
        sa.Column("secuencia", sa.BigInteger(), sa.Identity(always=False), nullable=False),
    )
    op.create_index("ix_mensaje_secuencia", "mensaje", ["secuencia"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_mensaje_secuencia", table_name="mensaje")
    op.drop_column("mensaje", "secuencia")
