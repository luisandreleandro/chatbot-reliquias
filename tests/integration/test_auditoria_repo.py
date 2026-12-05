"""Auditoría en PostgreSQL real (T4.3, RF-7).

Lo que hay que garantizar: cada ejecución de tool queda registrada con su `request_id` y su
conversación, la consulta **solo** devuelve lo del propio usuario y el borrado (por usuario o por
retención) nunca toca a nadie más. Todo con `rollback` al final para no ensuciar la base.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import auditoria_repo as repo
from app.db import conversacion_repo
from app.db.models import AuditoriaTool
from app.tools.registry import EntradaDeAuditoria

pytestmark = [pytest.mark.integration]

USUARIO = "auditoria-prueba@dominio.pe"
OTRO = "auditoria-otro@dominio.pe"


def _entrada(
    tool: str = "contar_registros", *, ok: bool = True, **campos: object
) -> EntradaDeAuditoria:
    base: dict[str, object] = {
        "tool": tool,
        "username": USUARIO,
        "ok": ok,
        "ms": 12,
        "filas": 3,
        "request_id": "req-auditoria",
        "conversacion_id": None,
        "parametros": {"cod_form": 1092},
    }
    base.update(campos)
    return EntradaDeAuditoria(**base)  # type: ignore[arg-type]


@pytest.fixture
async def sesion(sesion_pg: AsyncSession) -> AsyncSession:
    yield sesion_pg
    await sesion_pg.rollback()


async def _contar(sesion: AsyncSession, username: str) -> int:
    """Cuenta las filas de auditoría de un usuario (evita ver las de otras pruebas)."""
    return int(
        await sesion.scalar(
            select(func.count())
            .select_from(AuditoriaTool)
            .where(AuditoriaTool.username == username)
        )
        or 0
    )


class TestRegistrar:
    """Persistir las ejecuciones de un turno."""

    async def test_guarda_lo_que_hace_falta_para_reproducir(self, sesion: AsyncSession) -> None:
        await repo.registrar(sesion, [_entrada(error="NO_ENCONTRADO", ok=False)])

        filas = await repo.listar(sesion, USUARIO)

        assert len(filas) == 1
        fila = filas[0]
        assert (fila["tool"], fila["ok"], fila["error"]) == (
            "contar_registros",
            False,
            "NO_ENCONTRADO",
        )
        assert fila["request_id"] == "req-auditoria"
        assert fila["parametros"] == {"cod_form": 1092}
        assert fila["ms"] == 12
        assert fila["filas"] == 3
        assert fila["creado_en"] is not None

    async def test_registra_varias_tools_del_mismo_turno(self, sesion: AsyncSession) -> None:
        await repo.registrar(
            sesion,
            [_entrada("buscar_campo"), _entrada("obtener_valor_campo"), _entrada("olvidar")],
        )

        assert await _contar(sesion, USUARIO) == 3

    async def test_sin_entradas_no_escribe_nada(self, sesion: AsyncSession) -> None:
        assert await repo.registrar(sesion, []) == 0
        assert await _contar(sesion, USUARIO) == 0

    async def test_la_conversacion_se_hereda_del_turno(self, sesion: AsyncSession) -> None:
        """La entrada la trae el contexto; si falta, se usa la del turno."""
        conversacion_id = await conversacion_repo.crear_conversacion(
            sesion, USUARIO, cod_form_defecto=1092
        )

        await repo.registrar(sesion, [_entrada()], conversacion_id=conversacion_id)

        filas = await repo.listar(sesion, USUARIO)
        assert filas[0]["conversacion_id"] == conversacion_id

    async def test_la_conversacion_de_la_entrada_manda(self, sesion: AsyncSession) -> None:
        """`ctx.conversacion_id` es la fuente; el parámetro solo cubre el caso de que falte."""
        propia = await conversacion_repo.crear_conversacion(sesion, USUARIO, cod_form_defecto=1092)
        otra = await conversacion_repo.crear_conversacion(sesion, USUARIO, cod_form_defecto=1092)

        await repo.registrar(sesion, [_entrada(conversacion_id=propia)], conversacion_id=otra)

        assert (await repo.listar(sesion, USUARIO))[0]["conversacion_id"] == propia

    async def test_sin_request_id_no_revienta(self, sesion: AsyncSession) -> None:
        """El campo es obligatorio en la tabla: un turno sin traza no puede tumbar la escritura."""
        await repo.registrar(sesion, [_entrada(request_id=None)])

        assert (await repo.listar(sesion, USUARIO))[0]["request_id"] == "sin-request-id"


class TestListar:
    """Consultar la auditoría propia."""

    async def test_solo_devuelve_lo_del_usuario(self, sesion: AsyncSession) -> None:
        await repo.registrar(sesion, [_entrada()])
        await repo.registrar(sesion, [_entrada(username=OTRO, tool="contar_checklist")])

        ajenas = await repo.listar(sesion, OTRO)

        assert [f["tool"] for f in ajenas] == ["contar_checklist"]
        assert [f["tool"] for f in await repo.listar(sesion, USUARIO)] == ["contar_registros"]

    async def test_lo_mas_reciente_primero(self, sesion: AsyncSession) -> None:
        for tool in ("uno", "dos", "tres"):
            await repo.registrar(sesion, [_entrada(tool)])

        filas = await repo.listar(sesion, USUARIO)

        assert [f["tool"] for f in filas] == ["tres", "dos", "uno"]

    async def test_filtra_por_tool_y_por_conversacion(self, sesion: AsyncSession) -> None:
        conversacion_id = await conversacion_repo.crear_conversacion(
            sesion, USUARIO, cod_form_defecto=1092
        )
        await repo.registrar(sesion, [_entrada("buscar_campo", conversacion_id=conversacion_id)])
        await repo.registrar(sesion, [_entrada("contar_registros")])

        por_tool = await repo.listar(sesion, USUARIO, tool="buscar_campo")
        por_conversacion = await repo.listar(sesion, USUARIO, conversacion_id=conversacion_id)

        assert [f["tool"] for f in por_tool] == ["buscar_campo"]
        assert [f["tool"] for f in por_conversacion] == ["buscar_campo"]

    async def test_el_limite_acota(self, sesion: AsyncSession) -> None:
        for _ in range(4):
            await repo.registrar(sesion, [_entrada()])

        assert len(await repo.listar(sesion, USUARIO, limite=2)) == 2

    async def test_sin_datos_devuelve_lista_vacia(self, sesion: AsyncSession) -> None:
        assert await repo.listar(sesion, "nadie@dominio.pe") == []


class TestBorrar:
    """Borrado por usuario y retención por antigüedad (04_SEGURIDAD §8)."""

    async def test_borra_solo_lo_del_usuario(self, sesion: AsyncSession) -> None:
        await repo.registrar(sesion, [_entrada(), _entrada()])
        await repo.registrar(sesion, [_entrada(username=OTRO)])

        borradas = await repo.borrar(sesion, USUARIO)

        assert borradas == 2
        assert await _contar(sesion, USUARIO) == 0
        assert await _contar(sesion, OTRO) == 1

    async def test_borra_lo_anterior_a_una_fecha(self, sesion: AsyncSession) -> None:
        await repo.registrar(sesion, [_entrada("vieja")])
        antiguo = datetime.now(UTC) - timedelta(days=30)
        await sesion.execute(
            AuditoriaTool.__table__.update()
            .where(AuditoriaTool.tool == "vieja")
            .values(creado_en=antiguo)
        )
        await repo.registrar(sesion, [_entrada("nueva")])

        borradas = await repo.borrar(
            sesion, USUARIO, antes_de=datetime.now(UTC) - timedelta(days=1)
        )

        assert borradas == 1
        assert [f["tool"] for f in await repo.listar(sesion, USUARIO)] == ["nueva"]

    async def test_retencion_por_antiguedad(self, sesion: AsyncSession) -> None:
        """La única operación global: borra lo antiguo de todos, sin leer datos de nadie."""
        await repo.registrar(sesion, [_entrada("vieja-usuario")])
        await repo.registrar(sesion, [_entrada("vieja-otro", username=OTRO)])
        antiguo = datetime.now(UTC) - timedelta(days=400)
        await sesion.execute(
            AuditoriaTool.__table__.update()
            .where(AuditoriaTool.tool.in_(["vieja-usuario", "vieja-otro"]))
            .values(creado_en=antiguo)
        )

        borradas = await repo.borrar_anteriores_a(sesion, dias=180)

        assert borradas >= 2
        assert await _contar(sesion, USUARIO) == 0
        assert await _contar(sesion, OTRO) == 0


class TestRequestId:
    """La traza del turno es lo que enlaza la respuesta con lo que pasó por dentro."""

    async def test_las_entradas_de_un_turno_comparten_request_id(
        self, sesion: AsyncSession
    ) -> None:
        identificador = str(uuid.uuid4())
        await repo.registrar(
            sesion,
            [
                _entrada("buscar_campo", request_id=identificador),
                _entrada(request_id=identificador),
            ],
        )

        filas = await repo.listar(sesion, USUARIO)

        assert {f["request_id"] for f in filas} == {identificador}
