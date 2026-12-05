"""Repositorio de conversaciones contra PostgreSQL real (T4.2).

Comprueba lo que no se puede comprobar con dobles: orden y recorte del historial, **aislamiento
por usuario** (un `conversation_id` ajeno no se distingue de uno inexistente), estado de trabajo,
resumen, borrado de lo ya resumido y cierre por inactividad. Todo con `rollback` al final.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import conversacion_repo as repo
from app.db import models

pytestmark = [pytest.mark.integration]

USUARIO = "prueba@dominio.pe"
OTRO = "intruso@dominio.pe"


@pytest.fixture
async def conversacion(sesion_pg: AsyncSession) -> uuid.UUID:
    """Conversación del usuario de prueba, borrada al terminar la prueba."""
    identificador = await repo.crear_conversacion(
        sesion_pg, USUARIO, cod_form_defecto=1092, estado={"cod_form": 1092}
    )
    yield identificador
    await sesion_pg.rollback()


class TestHistorial:
    """El modelo recibe los mensajes en orden y solo los relevantes."""

    async def test_devuelve_los_mensajes_en_orden_cronologico(
        self, sesion_pg: AsyncSession, conversacion: uuid.UUID
    ) -> None:
        for indice in range(3):
            await repo.agregar_mensaje(sesion_pg, conversacion, "user", f"pregunta {indice}")
            await repo.agregar_mensaje(sesion_pg, conversacion, "assistant", f"respuesta {indice}")

        historial = await repo.historial(sesion_pg, conversacion)

        assert [m["content"] for m in historial] == [
            "pregunta 0",
            "respuesta 0",
            "pregunta 1",
            "respuesta 1",
            "pregunta 2",
            "respuesta 2",
        ]

    async def test_el_limite_se_queda_con_los_ultimos(
        self, sesion_pg: AsyncSession, conversacion: uuid.UUID
    ) -> None:
        await repo.agregar_mensaje(sesion_pg, conversacion, "user", "vieja")
        await repo.agregar_mensaje(sesion_pg, conversacion, "assistant", "vieja respuesta")
        await repo.agregar_mensaje(sesion_pg, conversacion, "user", "nueva")
        await repo.agregar_mensaje(sesion_pg, conversacion, "assistant", "nueva respuesta")

        historial = await repo.historial(sesion_pg, conversacion, limite=2)

        assert [m["content"] for m in historial] == ["nueva", "nueva respuesta"]

    async def test_las_observaciones_de_tools_no_vuelven_al_modelo(
        self, sesion_pg: AsyncSession, conversacion: uuid.UUID
    ) -> None:
        await repo.agregar_mensaje(sesion_pg, conversacion, "user", "¿cuántos hay?")
        await repo.agregar_mensaje(sesion_pg, conversacion, "tool", '{"ok": true, "filas": 1}')
        await repo.agregar_mensaje(sesion_pg, conversacion, "assistant", "Hay 36.")

        historial = await repo.historial(sesion_pg, conversacion)

        assert [m["role"] for m in historial] == ["user", "assistant"]

    async def test_guarda_el_consumo_de_tokens(
        self, sesion_pg: AsyncSession, conversacion: uuid.UUID
    ) -> None:
        await repo.agregar_mensaje(
            sesion_pg,
            conversacion,
            "assistant",
            "Hay 36.",
            tokens_prompt=1200,
            tokens_completion=30,
        )

        mensajes = await repo.mensajes_para_resumen(sesion_pg, conversacion)

        assert mensajes[0]["tokens"] == 1230


class TestAislamiento:
    """RF-24: el `conversation_id` viene del cliente, así que se filtra por `username`."""

    async def test_otro_usuario_no_ve_la_conversacion(
        self, sesion_pg: AsyncSession, conversacion: uuid.UUID
    ) -> None:
        assert (
            await repo.obtener_conversacion(sesion_pg, conversacion, username=USUARIO) is not None
        )
        assert await repo.obtener_conversacion(sesion_pg, conversacion, username=OTRO) is None

    async def test_una_conversacion_inexistente_es_lo_mismo_que_una_ajena(
        self, sesion_pg: AsyncSession
    ) -> None:
        inventada = uuid.uuid4()

        assert await repo.obtener_conversacion(sesion_pg, inventada, username=OTRO) is None

    async def test_la_conversacion_activa_es_del_propio_usuario(
        self, sesion_pg: AsyncSession, conversacion: uuid.UUID
    ) -> None:
        propia = await repo.conversacion_activa(sesion_pg, USUARIO, minutos=30)
        ajena = await repo.conversacion_activa(sesion_pg, OTRO, minutos=30)

        assert propia is not None and propia.id == conversacion
        assert ajena is None


class TestEstadoYResumen:
    """El estado de trabajo y el resumen viven en la conversación."""

    async def test_guarda_el_estado_de_trabajo(
        self, sesion_pg: AsyncSession, conversacion: uuid.UUID
    ) -> None:
        await repo.guardar_estado(
            sesion_pg, conversacion, {"cod_form": 1121, "correlativo": "CHV0000000001"}
        )

        guardada = await repo.obtener_conversacion(sesion_pg, conversacion, username=USUARIO)

        assert guardada is not None
        assert guardada.estado == {"cod_form": 1121, "correlativo": "CHV0000000001"}

    async def test_guarda_y_borra_el_resumen(
        self, sesion_pg: AsyncSession, conversacion: uuid.UUID
    ) -> None:
        await repo.guardar_resumen(sesion_pg, conversacion, "Consultó el 1092.")
        guardada = await repo.obtener_conversacion(sesion_pg, conversacion, username=USUARIO)
        assert guardada is not None and guardada.resumen == "Consultó el 1092."

        await repo.guardar_resumen(sesion_pg, conversacion, None)
        await sesion_pg.refresh(guardada)
        assert guardada.resumen is None

    async def test_al_agregar_un_mensaje_se_actualiza_la_marca_de_tiempo(
        self, sesion_pg: AsyncSession, conversacion: uuid.UUID
    ) -> None:
        antes = (
            await repo.obtener_conversacion(sesion_pg, conversacion, username=USUARIO)
        ).actualizada_en  # type: ignore[union-attr]

        await repo.agregar_mensaje(sesion_pg, conversacion, "user", "hola")
        await sesion_pg.flush()
        despues = (
            await repo.obtener_conversacion(sesion_pg, conversacion, username=USUARIO)
        ).actualizada_en  # type: ignore[union-attr]

        assert despues is not None and antes is not None
        assert despues >= antes


class TestMantenimiento:
    """Borrado de lo ya resumido y cierre de sesiones inactivas."""

    async def test_resumir_hasta_borra_los_mensajes_mas_antiguos(
        self, sesion_pg: AsyncSession, conversacion: uuid.UUID
    ) -> None:
        for indice in range(4):
            await repo.agregar_mensaje(sesion_pg, conversacion, "user", f"m{indice}")

        borrados = await repo.resumir_hasta(sesion_pg, conversacion, hasta=3)
        restantes = await repo.historial(sesion_pg, conversacion)

        assert borrados == 3
        assert [m["content"] for m in restantes] == ["m3"]

    async def test_cerrar_por_inactividad_solo_cierra_las_viejas(
        self, sesion_pg: AsyncSession, conversacion: uuid.UUID
    ) -> None:
        antigua = await repo.crear_conversacion(sesion_pg, USUARIO)
        await sesion_pg.execute(
            sa.text("UPDATE conversacion SET actualizada_en = :cuando WHERE id = :id"),
            {"cuando": datetime.now(UTC) - timedelta(hours=3), "id": antigua},
        )

        cerradas = await repo.cerrar_conversaciones_inactivas(sesion_pg, minutos=30)

        assert antigua in cerradas
        assert conversacion not in cerradas, "la recién usada sigue abierta"

    async def test_los_mensajes_se_borran_con_la_conversacion(
        self, sesion_pg: AsyncSession, conversacion: uuid.UUID
    ) -> None:
        await repo.agregar_mensaje(sesion_pg, conversacion, "user", "hola")
        await sesion_pg.execute(
            sa.text("DELETE FROM conversacion WHERE id = :id"), {"id": conversacion}
        )

        restantes = await sesion_pg.scalar(
            sa.text("SELECT COUNT(*) FROM mensaje WHERE conversacion_id = :id"),
            {"id": conversacion},
        )

        assert restantes == 0
        assert await sesion_pg.get(models.Conversacion, conversacion) is None
