"""Preparar y cerrar un turno con PostgreSQL real (T4.2).

Comprueba el ciclo completo de la memoria de corto plazo: crear/retomar la conversación, ventana
de historial, resumen rodante cuando el historial supera el presupuesto (con un resumidor de
mentira, sin gastar LLM) y persistencia de mensajes, tokens y estado de trabajo.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db import conversacion_repo as repo
from app.llm.client import RespuestaLLM
from app.memory import session as sesion_de_memoria

pytestmark = [pytest.mark.integration]

USUARIO = "prueba@dominio.pe"
OTRO = "intruso@dominio.pe"


class ResumidorFalso:
    """Resumidor que no gasta LLM y devuelve siempre el mismo texto."""

    def __init__(
        self, texto: str = "Consultó registros del formulario 1092.", *, falla: bool = False
    ):
        self.texto = texto
        self.falla = falla
        self.llamadas = 0

    async def completar(self, mensajes: list[dict[str, Any]], **_: Any) -> RespuestaLLM:
        self.llamadas += 1
        if self.falla:
            raise RuntimeError("el modelo no respondió")
        return RespuestaLLM(contenido=self.texto, finish_reason="stop")


@pytest.fixture
def ajustes(settings: Settings) -> Settings:
    """Ajustes con presupuesto de tokens pequeño, para forzar el resumen."""
    return settings.model_copy(update={"history_tokens_budget": 300, "history_turns": 2})


@pytest.fixture
async def limpiar(sesion_pg: AsyncSession):
    """Borra lo que deje la prueba (la base de desarrollo no debe acumular basura)."""
    yield
    await sesion_pg.execute(
        sa.text("DELETE FROM conversacion WHERE username = ANY(:usuarios)"),
        {"usuarios": [USUARIO, OTRO]},
    )
    await sesion_pg.commit()


class TestPreparar:
    """Antes del turno: conversación, ventana y resumen."""

    async def test_sin_conversacion_previa_abre_una_nueva(
        self, sesion_pg: AsyncSession, ajustes: Settings
    ) -> None:
        contexto = await sesion_de_memoria.preparar(
            sesion_pg, ajustes, username=USUARIO, cod_form=1092
        )

        assert contexto.historial == []
        assert contexto.estado == {"cod_form": 1092}
        guardada = await repo.obtener_conversacion(
            sesion_pg, contexto.conversacion_id, username=USUARIO
        )
        assert guardada is not None and guardada.cod_form_defecto == 1092

    async def test_retoma_la_conversacion_abierta_del_usuario(
        self, sesion_pg: AsyncSession, ajustes: Settings
    ) -> None:
        """«¿y en MEDIO AMBIENTE?»: el usuario no repite el contexto ni el identificador."""
        primera = await sesion_de_memoria.preparar(
            sesion_pg, ajustes, username=USUARIO, cod_form=1121
        )
        await sesion_de_memoria.registrar_pregunta(
            sesion_pg, primera.conversacion_id, "¿cuántos NO CUMPLE tiene CHV0000000001?"
        )
        await sesion_de_memoria.registrar_respuesta(
            sesion_pg,
            primera.conversacion_id,
            texto="Ninguno.",
            estado={"cod_form": 1121, "correlativo": "CHV0000000001"},
        )

        segunda = await sesion_de_memoria.preparar(
            sesion_pg, ajustes, username=USUARIO, cod_form=1121
        )

        assert segunda.conversacion_id == primera.conversacion_id
        assert [m["content"] for m in segunda.historial] == [
            "¿cuántos NO CUMPLE tiene CHV0000000001?",
            "Ninguno.",
        ]
        assert segunda.estado["correlativo"] == "CHV0000000001", "el estado vuelve al runtime"

    async def test_la_conversacion_de_otro_usuario_no_se_reutiliza(
        self, sesion_pg: AsyncSession, ajustes: Settings
    ) -> None:
        ajena = await repo.crear_conversacion(sesion_pg, OTRO, cod_form_defecto=1092)

        contexto = await sesion_de_memoria.preparar(
            sesion_pg, ajustes, username=USUARIO, conversacion_id=ajena
        )

        assert contexto.conversacion_id != ajena
        assert contexto.historial == []

    async def test_una_conversacion_inexistente_abre_una_nueva(
        self, sesion_pg: AsyncSession, ajustes: Settings
    ) -> None:
        contexto = await sesion_de_memoria.preparar(
            sesion_pg, ajustes, username=USUARIO, conversacion_id=uuid.uuid4()
        )

        assert contexto.historial == []
        assert contexto.conversacion_id is not None


class TestVentanaYResumen:
    """El historial largo se recorta y lo viejo se condensa."""

    async def test_historial_corto_no_toca_el_resumen(
        self, sesion_pg: AsyncSession, ajustes: Settings
    ) -> None:
        conversacion = await repo.crear_conversacion(sesion_pg, USUARIO, cod_form_defecto=1092)
        await repo.agregar_mensaje(sesion_pg, conversacion, "user", "hola")
        await repo.agregar_mensaje(sesion_pg, conversacion, "assistant", "buenas")
        resumidor = ResumidorFalso()

        contexto = await sesion_de_memoria.preparar(
            sesion_pg, ajustes, username=USUARIO, conversacion_id=conversacion, resumidor=resumidor
        )

        assert resumidor.llamadas == 0
        assert contexto.resumido is False
        assert len(contexto.historial) == 2

    async def test_historial_largo_genera_resumen_y_borra_lo_resumido(
        self, sesion_pg: AsyncSession, ajustes: Settings
    ) -> None:
        conversacion = await repo.crear_conversacion(sesion_pg, USUARIO, cod_form_defecto=1092)
        for indice in range(8):
            await repo.agregar_mensaje(
                sesion_pg, conversacion, "user", f"pregunta {indice} " + "x" * 200
            )
            await repo.agregar_mensaje(sesion_pg, conversacion, "assistant", f"respuesta {indice}")
        resumidor = ResumidorFalso()

        contexto = await sesion_de_memoria.preparar(
            sesion_pg, ajustes, username=USUARIO, conversacion_id=conversacion, resumidor=resumidor
        )

        assert resumidor.llamadas == 1, "una sola llamada para resumir"
        assert contexto.resumido is True
        assert "Consultó registros" in contexto.bloque_de_resumen
        assert len(contexto.historial) == 4, "ventana de 2 turnos"
        guardada = await repo.obtener_conversacion(sesion_pg, conversacion, username=USUARIO)
        assert guardada is not None and guardada.resumen == resumidor.texto
        pendientes = await repo.historial(sesion_pg, conversacion)
        assert len(pendientes) == 4, "los mensajes resumidos se borran de la conversación"

    async def test_si_el_resumen_falla_se_conserva_el_anterior(
        self, sesion_pg: AsyncSession, ajustes: Settings
    ) -> None:
        conversacion = await repo.crear_conversacion(sesion_pg, USUARIO, cod_form_defecto=1092)
        await repo.guardar_resumen(sesion_pg, conversacion, "Resumen previo")
        for indice in range(8):
            await repo.agregar_mensaje(
                sesion_pg, conversacion, "user", f"pregunta {indice} " + "x" * 200
            )
            await repo.agregar_mensaje(sesion_pg, conversacion, "assistant", "vale")

        contexto = await sesion_de_memoria.preparar(
            sesion_pg,
            ajustes,
            username=USUARIO,
            conversacion_id=conversacion,
            resumidor=ResumidorFalso(falla=True),
        )

        assert contexto.resumido is False
        assert "Resumen previo" in contexto.bloque_de_resumen
        assert len(await repo.historial(sesion_pg, conversacion)) == 16, "no se borra nada"


class TestRegistrarTurno:
    """Después del turno: mensajes, tokens y estado."""

    async def test_guarda_los_dos_mensajes_con_su_consumo(
        self, sesion_pg: AsyncSession, ajustes: Settings
    ) -> None:
        contexto = await sesion_de_memoria.preparar(
            sesion_pg, ajustes, username=USUARIO, cod_form=1092
        )

        await sesion_de_memoria.registrar_pregunta(
            sesion_pg, contexto.conversacion_id, "¿Cuántos rechazados hay?"
        )
        await sesion_de_memoria.registrar_respuesta(
            sesion_pg,
            contexto.conversacion_id,
            texto="Hay 36.",
            tokens_prompt=4000,
            tokens_completion=120,
        )

        historial = await repo.historial(sesion_pg, contexto.conversacion_id)
        assert [m["role"] for m in historial] == ["user", "assistant"]
        mensajes = await repo.mensajes_para_resumen(sesion_pg, contexto.conversacion_id)
        assert mensajes[-1]["tokens"] == 4120

    async def test_guarda_el_estado_de_trabajo(
        self, sesion_pg: AsyncSession, ajustes: Settings
    ) -> None:
        contexto = await sesion_de_memoria.preparar(
            sesion_pg, ajustes, username=USUARIO, cod_form=1121
        )

        await sesion_de_memoria.registrar_respuesta(
            sesion_pg,
            contexto.conversacion_id,
            texto="Ninguno.",
            estado={"cod_form": 1121, "correlativo": "CHV0000000001"},
        )

        guardada = await repo.obtener_conversacion(
            sesion_pg, contexto.conversacion_id, username=USUARIO
        )
        assert guardada is not None
        assert guardada.estado == {"cod_form": 1121, "correlativo": "CHV0000000001"}
