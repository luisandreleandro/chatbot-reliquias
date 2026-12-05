"""Modelos ORM del estado del bot (`docs/02_DISENO.md §7`).

Un solo lugar declara el esquema: de aquí sale la migración de Alembic y de aquí leen los
repositorios de la Fase 4. Los nombres de tabla y columna están en español, como el resto del
proyecto.

Nada de esto son datos de negocio: los registros de formularios se consultan siempre en SQL
Server. Y ninguna tabla guarda valores de campos de registros (D14): la memoria de largo plazo
solo almacena lo que el usuario declara o prefiere.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

#: Rol de un mensaje en la conversación.
ROLES_DE_MENSAJE = ("system", "user", "assistant", "tool")
#: Tipos de memoria de largo plazo (D14): preferencias, alias, hechos y resúmenes.
TIPOS_DE_MEMORIA = ("preferencia", "alias", "hecho", "resumen", "consulta_frecuente")
#: Tipos del contexto de negocio por formulario (Fase 10, RF-25/D78). Los dos primeros son
#: **términos** (dato determinista para la búsqueda de campos); los dos últimos, **texto** para el
#: prompt. La distinción no es cosmética: un término se resuelve sin el modelo, una regla no.
TIPOS_DE_CONTEXTO = ("sinonimo", "termino", "regla", "asuncion")
#: Tipos de contexto que alimentan la búsqueda de campos (los demás son texto del prompt).
TIPOS_DE_TERMINO = ("sinonimo", "termino")


class Base(DeclarativeBase):
    """Base declarativa con `id`/fechas por defecto para las tablas del bot."""


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )


def _creado_en() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class Conversacion(Base):
    """Sesión de chat de un usuario sobre un formulario.

    `estado` es el **estado de trabajo** JSON (`cod_form`, `correlativo`, `seccion`, filtros
    vigentes) que permite resolver elipsis del tipo «¿y en MEDIO AMBIENTE?» (D41).
    """

    __tablename__ = "conversacion"
    __table_args__ = (Index("ix_conversacion_username_creada_en", "username", "creada_en"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    username: Mapped[str] = mapped_column(Text, nullable=False)
    cod_form_defecto: Mapped[int | None] = mapped_column(Integer)
    estado: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    resumen: Mapped[str | None] = mapped_column(Text)
    cerrada: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    creada_en: Mapped[datetime] = _creado_en()
    actualizada_en: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    mensajes: Mapped[list[Mensaje]] = relationship(
        back_populates="conversacion",
        cascade="all, delete-orphan",
        order_by="Mensaje.secuencia",
    )


class Mensaje(Base):
    """Un turno de la conversación: lo del usuario, lo del bot y las observaciones de tools.

    `secuencia` es la columna de orden: dentro de una transacción, `now()` devuelve la **hora de
    inicio** de la transacción, así que todos los mensajes de un turno comparten `creado_en` y
    ordenar por fecha dejaría el historial en orden aleatorio (verificado: el historial salía
    desordenado y `resumir_hasta` borraba los mensajes equivocados).
    """

    __tablename__ = "mensaje"
    __table_args__ = (
        Index("ix_mensaje_conversacion_creado_en", "conversacion_id", "creado_en"),
        Index("ix_mensaje_secuencia", "secuencia", unique=True),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    secuencia: Mapped[int] = mapped_column(BigInteger, Identity(always=False), nullable=False)
    conversacion_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversacion.id", ondelete="CASCADE"), nullable=False
    )
    rol: Mapped[str] = mapped_column(String(16), nullable=False)
    contenido: Mapped[str] = mapped_column(Text, nullable=False, default="")
    creado_en: Mapped[datetime] = _creado_en()
    tokens_prompt: Mapped[int | None] = mapped_column(Integer)
    tokens_completion: Mapped[int | None] = mapped_column(Integer)

    conversacion: Mapped[Conversacion] = relationship(back_populates="mensajes")


class MemoriaUsuario(Base):
    """Memoria de largo plazo: preferencias, alias, hechos declarados y resúmenes (D14).

    **Nunca** guarda valores de registros de negocio. `vector_id` apunta al punto equivalente en
    Qdrant (Qdrant es el índice de búsqueda; PostgreSQL, la fuente de verdad).
    """

    __tablename__ = "memoria_usuario"
    __table_args__ = (
        Index("ix_memoria_usuario_username_tipo", "username", "tipo"),
        # Búsqueda difusa de texto (`pg_trgm`) cuando Qdrant no está disponible (fallback D14).
        Index(
            "ix_memoria_usuario_texto_trgm",
            "texto",
            postgresql_using="gin",
            postgresql_ops={"texto": "gin_trgm_ops"},
        ),
        Index("ix_memoria_usuario_username_creada_en", "username", "creada_en"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    username: Mapped[str] = mapped_column(Text, nullable=False)
    tipo: Mapped[str] = mapped_column(String(32), nullable=False)
    texto: Mapped[str] = mapped_column(Text, nullable=False)
    importancia: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, default=1, server_default=text("1")
    )
    origen: Mapped[str] = mapped_column(String(32), nullable=False, default="extractor")
    conversacion_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("conversacion.id", ondelete="SET NULL")
    )
    vector_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    creada_en: Mapped[datetime] = _creado_en()
    actualizada_en: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    expira_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Artefacto(Base):
    """Metadatos de un artefacto (gráfico o archivo) generado por una tool (Fase 9).

    El contenido vive en `ARTIFACTS_DIR`; aquí se guarda **de quién es** para que
    `GET /v1/artifacts/{id}` no lo sirva a otro usuario.
    """

    __tablename__ = "artefacto"
    __table_args__ = (Index("ix_artefacto_username_creado_en", "username", "creado_en"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    username: Mapped[str] = mapped_column(Text, nullable=False)
    conversacion_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("conversacion.id", ondelete="CASCADE")
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    mime: Mapped[str] = mapped_column(String(128), nullable=False)
    titulo: Mapped[str] = mapped_column(Text, nullable=False, default="")
    ruta: Mapped[str] = mapped_column(Text, nullable=False)
    bytes: Mapped[int | None] = mapped_column(Integer)
    meta: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    creado_en: Mapped[datetime] = _creado_en()
    expira_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuditoriaTool(Base):
    """Una ejecución de tool: qué se pidió, cuánto tardó y si falló (RF-14).

    `parametros` guarda lo que el modelo envió, ya validado por el esquema de la tool: sirve para
    reproducir un caso, **no** para responder consultas.
    """

    __tablename__ = "auditoria_tool"
    __table_args__ = (Index("ix_auditoria_tool_username_creado_en", "username", "creado_en"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    request_id: Mapped[str] = mapped_column(String(64), nullable=False)
    conversacion_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("conversacion.id", ondelete="SET NULL")
    )
    username: Mapped[str] = mapped_column(Text, nullable=False)
    tool: Mapped[str] = mapped_column(String(64), nullable=False)
    parametros: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    filas: Mapped[int | None] = mapped_column(Integer)
    ms: Mapped[int | None] = mapped_column(Integer)
    ok: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    error: Mapped[str | None] = mapped_column(Text)
    creado_en: Mapped[datetime] = _creado_en()


class Feedback(Base):
    """Valoración de una respuesta por parte del usuario (US-11)."""

    __tablename__ = "feedback"
    __table_args__ = (Index("ix_feedback_username_creado_en", "username", "creado_en"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    mensaje_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("mensaje.id", ondelete="CASCADE"), nullable=False
    )
    username: Mapped[str] = mapped_column(Text, nullable=False)
    rating: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    comentario: Mapped[str | None] = mapped_column(Text)
    creado_en: Mapped[datetime] = _creado_en()


class ContextoFormulario(Base):
    """Conocimiento de negocio de **un formulario** (Fase 10, RF-25/D78).

    Es dato del **formulario**, no del usuario: un cambio afecta a todos los que consultan ese
    formulario, así que solo lo escribe un rol administrador y cada cambio queda en el historial
    (RF-26). Nunca guarda valores de registros: es **vocabulario** (`sinonimo`, `termino`) y
    **reglas de negocio** (`regla`, `asuncion`).

    Por qué nació: la prueba de humo de T9.11 (D76) midió que el motor es genérico y lo que falla
    es el vocabulario —«importe facturado» no resolvía en los formularios `1116` y `1127`, y en el
    `1127` se sumó `MONTODEIGV` en lugar de `IMPORTE`—. Hasta T10.7 ese vocabulario vivía en código
    (`catalog/sinonimos.py`, ya borrado), sin distinguir formulario ni poder ajustarse sin
    desplegar. Un formulario nuevo hereda el vocabulario con `scripts/sembrar_contexto.py`.
    """

    __tablename__ = "contexto_formulario"
    __table_args__ = (
        UniqueConstraint(
            "cod_form", "tipo", "clave", name="uq_contexto_formulario_cod_form_tipo_clave"
        ),
        Index("ix_contexto_formulario_cod_form_activo", "cod_form", "activo", "prioridad"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    cod_form: Mapped[int] = mapped_column(Integer, nullable=False)
    tipo: Mapped[str] = mapped_column(String(16), nullable=False)
    #: Lo que dice el usuario («importe facturado») o el título corto de la regla.
    clave: Mapped[str] = mapped_column(Text, nullable=False)
    #: A qué apunta el término (palabras que usa el catálogo) o el texto de la regla.
    valor: Mapped[str] = mapped_column(Text, nullable=False)
    #: Opcional: ancla el término a **un** campo concreto del formulario.
    campo: Mapped[str | None] = mapped_column(Text)
    #: Menor = primero. Ordena el bloque del prompt y prioriza dentro del mismo tipo.
    prioridad: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, default=100, server_default=text("100")
    )
    activo: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    creado_por: Mapped[str] = mapped_column(Text, nullable=False)
    creado_en: Mapped[datetime] = _creado_en()
    actualizado_por: Mapped[str | None] = mapped_column(Text)
    actualizado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ContextoFormularioHistorial(Base):
    """Historial de cambios del contexto por formulario (RF-26): autor, fecha y antes/después.

    **Sin clave foránea a propósito:** es un registro de auditoría y tiene que sobrevivir al
    borrado de la entrada que documenta. `antes`/`despues` guardan la fila completa en JSON para
    poder reconstruir qué cambió sin depender de los modelos actuales.
    """

    __tablename__ = "contexto_formulario_historial"
    __table_args__ = (
        Index("ix_contexto_historial_contexto_id", "contexto_id", "creado_en"),
        Index("ix_contexto_historial_cod_form_creado_en", "cod_form", "creado_en"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    #: Se guarda el formulario **en la propia fila**: sin esto, un borrado desaparecería del
    #: historial del formulario (la entrada ya no existe para poder deducirlo).
    cod_form: Mapped[int] = mapped_column(Integer, nullable=False)
    contexto_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    operacion: Mapped[str] = mapped_column(String(16), nullable=False)
    antes: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    despues: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    username: Mapped[str] = mapped_column(Text, nullable=False)
    creado_en: Mapped[datetime] = _creado_en()


#: Tablas del esquema, en orden de dependencia (lo usan las pruebas de la migración).
TABLAS: tuple[str, ...] = (
    Conversacion.__tablename__,
    Mensaje.__tablename__,
    MemoriaUsuario.__tablename__,
    Artefacto.__tablename__,
    AuditoriaTool.__tablename__,
    Feedback.__tablename__,
    ContextoFormulario.__tablename__,
    ContextoFormularioHistorial.__tablename__,
)

#: Retención por defecto de las trazas (días). Configurable en el entorno.
RETENCION_DIAS_POR_DEFECTO = 180
