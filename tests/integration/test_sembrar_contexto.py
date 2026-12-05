"""Copia de contexto entre formularios (`scripts.sembrar_contexto`, T10.7/D83).

Es la pieza que tapa el hueco que deja tener el vocabulario **en la base de datos**: un formulario
nuevo nace sin vocabulario, así que «monto» no le encuentra nada. Aquí se comprueba la copia de un
formulario a otro —con dos `cod_form` propios (`990003`/`990004`) y terminando en `rollback`, para
no ensuciar la base de desarrollo (D63)— y que las reglas, por defecto, **no** se copian.
"""

from __future__ import annotations

import argparse
import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db import contexto_repo
from app.db.pg import sesion_de_pg
from scripts import sembrar_contexto

pytestmark = [pytest.mark.integration]

PLANTILLA = 990003
NUEVO = 990004
AUTOR = "admin@dominio.pe"


@pytest.fixture(autouse=True)
def _cache_limpia() -> None:
    """La caché del contexto es del proceso: cada prueba empieza y termina sin residuos."""
    contexto_repo.invalidar()
    yield
    contexto_repo.invalidar()


async def _preparar_plantilla(sesion: AsyncSession) -> None:
    """La plantilla tiene vocabulario y una regla: solo lo primero viaja por defecto."""
    await contexto_repo.crear(
        sesion,
        cod_form=PLANTILLA,
        tipo="sinonimo",
        clave="monto",
        valor="importe, valor, total",
        username=AUTOR,
        prioridad=200,
    )
    await contexto_repo.crear(
        sesion,
        cod_form=PLANTILLA,
        tipo="termino",
        clave="importe facturado",
        valor="importe",
        campo="IMPORTE",
        username=AUTOR,
        prioridad=10,
    )
    await contexto_repo.crear(
        sesion,
        cod_form=PLANTILLA,
        tipo="regla",
        clave="Moneda",
        valor="Los importes se facturan en soles salvo que el comprobante diga otra moneda.",
        username=AUTOR,
    )


def _args(*extra: str) -> argparse.Namespace:
    """Argumentos como si se llamara al script desde la consola."""
    return sembrar_contexto.parse_args(["--desde", str(PLANTILLA), "--hasta", str(NUEVO), *extra])


class TestCopiaDeVocabulario:
    """`--desde` → `--hasta`: lo que viaja y lo que no."""

    async def test_copia_el_vocabulario_y_no_las_reglas(self, migrado: Settings) -> None:
        async with sesion_de_pg(migrado) as sesion:
            await _preparar_plantilla(sesion)

            codigo = await sembrar_contexto.copiar(sesion, _args())

            assert codigo == 0
            copiadas = await contexto_repo.listar(sesion, NUEVO)
            assert {fila["tipo"] for fila in copiadas} == {"sinonimo", "termino"}
            termino = next(fila for fila in copiadas if fila["tipo"] == "termino")
            assert termino["campo"] == "IMPORTE", "el anclaje al campo también se copia"
            assert termino["creado_por"] == sembrar_contexto.AUTOR_POR_DEFECTO
            await sesion.rollback()

    async def test_la_segunda_pasada_no_duplica(self, migrado: Settings) -> None:
        """Es idempotente: repetirlo no crea una segunda copia de lo mismo."""
        async with sesion_de_pg(migrado) as sesion:
            await _preparar_plantilla(sesion)
            await sembrar_contexto.copiar(sesion, _args())

            codigo = await sembrar_contexto.copiar(sesion, _args())

            assert codigo == 0
            assert await contexto_repo.contar_activos(sesion, NUEVO) == 2
            await sesion.rollback()

    async def test_sobrescribir_igual_a_la_plantilla(self, migrado: Settings) -> None:
        """Con `--sobrescribir`, lo que ya existía en el destino se pone como en la plantilla."""
        async with sesion_de_pg(migrado) as sesion:
            await _preparar_plantilla(sesion)
            await sembrar_contexto.copiar(sesion, _args())
            plantilla = await contexto_repo.listar(sesion, PLANTILLA)
            sinonimo = next(fila for fila in plantilla if fila["clave"] == "monto")
            await contexto_repo.actualizar(
                sesion,
                uuid.UUID(sinonimo["id"]),
                username=AUTOR,
                valor="importe, monto, total",
            )

            codigo = await sembrar_contexto.copiar(
                sesion,
                _args("--sobrescribir"),
            )

            assert codigo == 0
            copiadas = await contexto_repo.listar(sesion, NUEVO)
            creado = next(fila for fila in copiadas if fila["clave"] == "monto")
            assert creado["valor"] == "importe, monto, total"
            assert await contexto_repo.contar_activos(sesion, NUEVO) == 2
            await sesion.rollback()

    async def test_los_tipos_se_pueden_pedir(self, migrado: Settings) -> None:
        """Las reglas son texto de **ese** formulario: solo viajan si se piden explícitamente."""
        async with sesion_de_pg(migrado) as sesion:
            await _preparar_plantilla(sesion)

            await sembrar_contexto.copiar(
                sesion,
                _args("--tipos", "regla"),
            )

            copiadas = await contexto_repo.listar(sesion, NUEVO)
            assert [fila["tipo"] for fila in copiadas] == ["regla"]
            await sesion.rollback()


class TestCasosQueNoSeCopian:
    """Lo que el script rechaza, y que se rechaza **antes** de escribir nada."""

    async def test_no_copia_sobre_si_mismo(self, migrado: Settings) -> None:
        async with sesion_de_pg(migrado) as sesion:
            await _preparar_plantilla(sesion)

            codigo = await sembrar_contexto.copiar(
                sesion,
                sembrar_contexto.parse_args(["--desde", str(PLANTILLA), "--hasta", str(PLANTILLA)]),
            )

            assert codigo == 2
            assert await contexto_repo.contar_activos(sesion, PLANTILLA) == 3
            await sesion.rollback()

    async def test_plantilla_sin_contexto(self, migrado: Settings) -> None:
        async with sesion_de_pg(migrado) as sesion:
            codigo = await sembrar_contexto.copiar(sesion, _args())

            assert codigo == 1
            assert await contexto_repo.contar_activos(sesion, NUEVO) == 0
            await sesion.rollback()

    async def test_tipos_vacios(self, migrado: Settings) -> None:
        async with sesion_de_pg(migrado) as sesion:
            await _preparar_plantilla(sesion)

            codigo = await sembrar_contexto.copiar(
                sesion,
                _args("--tipos", " , "),
            )

            assert codigo == 2
            assert await contexto_repo.contar_activos(sesion, NUEVO) == 0
            await sesion.rollback()


class TestResumen:
    """`--listar` responde a «¿este formulario tiene vocabulario?»."""

    async def test_resumen_por_formulario(self, migrado: Settings) -> None:
        async with sesion_de_pg(migrado) as sesion:
            await _preparar_plantilla(sesion)

            resumen = await contexto_repo.resumen_por_formulario(sesion)

            de_la_plantilla = {
                fila["tipo"]: fila["total"] for fila in resumen if fila["cod_form"] == PLANTILLA
            }
            assert de_la_plantilla == {"regla": 1, "sinonimo": 1, "termino": 1}
            assert await sembrar_contexto.listar(sesion) == 0
            await sesion.rollback()
