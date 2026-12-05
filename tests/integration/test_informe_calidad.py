"""Consultas del informe de calidad contra PostgreSQL de verdad (T7.2).

Lo que se comprueba aquí es el **SQL agregado**: que los percentiles, los conteos por tool y los
tokens salgan bien y que la tabla vacía no rompa nada. Los datos que se escriben quedan en una
transacción que se deshace al terminar (`sesion_pg`); el análisis de textos («no sé» y fugas) se
prueba en `tests/unit/test_core_calidad.py`.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import auditoria_repo, conversacion_repo, feedback_repo
from app.db.auditoria_repo import registrar
from app.tools.registry import EntradaDeAuditoria

pytestmark = [pytest.mark.integration]

USUARIO = "informe-calidad@dominio.pe"
AHORA = datetime.now(UTC)
DESDE = AHORA - timedelta(hours=1)
#: Fecha en el futuro: sirve para exigir «no hay nada en el periodo» sin depender de lo que otras
#: pruebas hayan dejado escrito.
MANANA = AHORA + timedelta(days=1)


def _entrada(
    tool: str, *, ms: int, ok: bool = True, filas: int = 1, request: str = "informe"
) -> EntradaDeAuditoria:
    """Ejecución de tool de prueba, marcada con el usuario sintético."""
    return EntradaDeAuditoria(
        tool=tool, username=USUARIO, ok=ok, ms=ms, filas=filas, request_id=request
    )


class TestResumenPorTool:
    """Llamadas, errores y percentiles por tool.

    Las métricas se piden **acotadas a este usuario sintético** (`username=`) y las aserciones se
    hacen por **diferencia** (antes/después). Las dos cosas son necesarias por lo mismo: la base de
    desarrollo la comparten las pruebas y el bot en marcha, así que un agregado global está lleno
    de llamadas ajenas. Medido: con el bot en uso real, las 4 filas de esta prueba se diluían entre
    centenares y `ms_p95` daba 1.425 en vez de 1.500 (D63 otra vez).
    """

    async def _llamadas(self, sesion: AsyncSession) -> dict[str, int]:
        """Llamadas por tool en el periodo (antes de escribir nada)."""
        filas = await auditoria_repo.resumen_por_tool(sesion, desde=DESDE, username=USUARIO)
        return {str(fila["tool"]): int(fila["llamadas"]) for fila in filas}

    async def test_agrupa_y_calcula_percentiles(self, sesion_pg: AsyncSession) -> None:
        antes = await self._llamadas(sesion_pg)
        await registrar(
            sesion_pg,
            [
                _entrada("buscar_campo", ms=100),
                _entrada("buscar_campo", ms=200),
                _entrada("buscar_campo", ms=900),
                _entrada("contar_registros", ms=1_500, ok=False),
            ],
        )

        resumen = {
            fila["tool"]: fila
            for fila in await auditoria_repo.resumen_por_tool(
                sesion_pg, desde=DESDE, username=USUARIO
            )
        }

        buscar = resumen["buscar_campo"]
        assert buscar["llamadas"] - antes.get("buscar_campo", 0) == 3
        assert buscar["ms_max"] >= 900
        contar = resumen["contar_registros"]
        assert contar["llamadas"] - antes.get("contar_registros", 0) == 1
        assert contar["errores"] >= 1
        assert contar["ms_p95"] >= 1_500

    async def test_sin_datos_devuelve_vacio(self, sesion_pg: AsyncSession) -> None:
        """Antes de que nadie use el bot, el informe tiene que salir sin filas (no fallar)."""
        assert await auditoria_repo.resumen_por_tool(sesion_pg, desde=MANANA) == []
        assert await auditoria_repo.resumen_de_turnos(sesion_pg, desde=MANANA) == {
            "ejecuciones": 0,
            "turnos": 0,
            "errores": 0,
        }
        mensajes = await conversacion_repo.resumen_de_mensajes(sesion_pg, desde=MANANA)
        assert mensajes["mensajes"] == 0

    async def test_cuenta_turnos_distintos(self, sesion_pg: AsyncSession) -> None:
        antes = await auditoria_repo.resumen_de_turnos(sesion_pg, desde=DESDE)
        await registrar(
            sesion_pg,
            [
                _entrada("buscar_campo", ms=10, request="turno-a"),
                _entrada("buscar_campo", ms=10, request="turno-a"),
                _entrada("obtener_valor_campo", ms=10, request="turno-b"),
            ],
        )

        despues = await auditoria_repo.resumen_de_turnos(sesion_pg, desde=DESDE)

        # Tres ejecuciones nuevas en dos `request_id` distintos: los turnos no se duplican por
        # llamar dos veces a la misma tool dentro del turno.
        assert despues["ejecuciones"] - antes["ejecuciones"] == 3
        assert 1 <= despues["turnos"] - antes["turnos"] <= 2


class TestMensajesYRespuestas:
    """Tokens por rol y respuestas guardadas."""

    async def test_cuenta_tokens_por_rol(self, sesion_pg: AsyncSession) -> None:
        usuario = f"informe-mensajes-{datetime.now(UTC).timestamp()}@dominio.pe"
        conversacion = await conversacion_repo.crear_conversacion(
            sesion_pg, usuario, cod_form_defecto=1092
        )
        await conversacion_repo.agregar_mensaje(
            sesion_pg, conversacion, rol="user", contenido="¿cuántos hay?", tokens_prompt=100
        )
        await conversacion_repo.agregar_mensaje(
            sesion_pg,
            conversacion,
            rol="assistant",
            contenido="Hay 426 registros.",
            tokens_prompt=4_000,
            tokens_completion=30,
        )

        resumen = await conversacion_repo.resumen_de_mensajes(sesion_pg, desde=DESDE)

        assert resumen["preguntas"] >= 1
        assert resumen["tokens_prompt"] >= 4_100
        assert resumen["tokens_completion"] >= 30

    async def test_las_respuestas_vienen_recortadas(self, sesion_pg: AsyncSession) -> None:
        usuario = f"informe-larga-{datetime.now(UTC).timestamp()}@dominio.pe"
        conversacion = await conversacion_repo.crear_conversacion(sesion_pg, usuario)
        await conversacion_repo.agregar_mensaje(
            sesion_pg, conversacion, rol="assistant", contenido="x" * 5_000
        )

        respuestas = await conversacion_repo.ultimas_respuestas(sesion_pg, desde=DESDE, limite=50)

        assert respuestas
        assert all(len(respuesta) <= 1_000 for respuesta in respuestas)


class TestFeedbackDelPeriodo:
    """El informe tiene que **leer** el feedback del piloto (T8.2).

    `POST /v1/feedback` guardaba valoraciones que nadie consultaba: la tabla existía y la sección
    del informe no. Se comprueba **por diferencia**, como el resto del archivo: la base de
    desarrollo la comparten las pruebas y el bot en marcha.
    """

    async def _valorar(
        self,
        sesion: AsyncSession,
        *,
        rating: int,
        comentario: str | None = None,
        username: str = USUARIO,
    ) -> None:
        """Crea una conversación con una respuesta y la valora."""
        conversacion = await conversacion_repo.crear_conversacion(sesion, username)
        mensaje_id = await conversacion_repo.agregar_mensaje(
            sesion, conversacion, rol="assistant", contenido="Hay 36 comprobantes rechazados."
        )
        await feedback_repo.guardar(
            sesion,
            username=username,
            mensaje_id=mensaje_id,
            rating=rating,
            comentario=comentario,
        )

    async def test_cuenta_las_valoraciones_del_periodo(self, sesion_pg: AsyncSession) -> None:
        antes = await feedback_repo.resumen_de_feedback(sesion_pg, desde=DESDE)
        await self._valorar(sesion_pg, rating=1, comentario="Muy util")
        await self._valorar(sesion_pg, rating=-1, comentario="No era eso")

        despues = await feedback_repo.resumen_de_feedback(sesion_pg, desde=DESDE)

        assert despues["total"] - antes["total"] == 2
        assert despues["utiles"] - antes["utiles"] == 1
        assert despues["no_utiles"] - antes["no_utiles"] == 1
        assert "No era eso" in [c["comentario"] for c in despues["comentarios"]]

    async def test_counta_los_usuarios_distintos(self, sesion_pg: AsyncSession) -> None:
        otro = f"informe-otro-{datetime.now(UTC).timestamp()}@dominio.pe"
        await self._valorar(sesion_pg, rating=1, username=otro)

        resumen = await feedback_repo.resumen_de_feedback(sesion_pg, desde=DESDE)

        assert resumen["usuarios"] >= 1

    async def test_sin_valoraciones_devuelve_ceros(self, sesion_pg: AsyncSession) -> None:
        resumen = await feedback_repo.resumen_de_feedback(sesion_pg, desde=MANANA)

        assert resumen["total"] == 0
        assert resumen["comentarios"] == []
