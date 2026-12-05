"""Artefactos contra PostgreSQL real y disco de verdad (T4.3b).

Comprueba lo que no se puede simular: que el archivo se escriba **y** quede registrado de quién es,
que la descarga de otro usuario falle igual que un identificador inventado, que la caducidad corte
el acceso y que la limpieza borre filas y archivos. Todo con `rollback` al terminar.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.artifacts import store
from app.artifacts.maintenance import purgar_caducados
from app.artifacts.store import AlmacenDeArtefactos
from app.config import Settings
from app.core.errors import NoEncontrado
from app.db import conversacion_repo
from app.db.models import Artefacto as FilaArtefacto

pytestmark = [pytest.mark.integration]

USUARIO = "artefactos-prueba@dominio.pe"
OTRO = "artefactos-otro@dominio.pe"


@pytest.fixture
def settings_artefactos(settings: Settings, tmp_path: Path) -> Settings:
    """Directorio temporal: las pruebas no escriben en el `ARTIFACTS_DIR` del proyecto."""
    return settings.model_copy(update={"artifacts_dir": tmp_path, "vector_enabled": False})


@pytest.fixture
async def almacen(sesion_pg: AsyncSession, settings_artefactos: Settings) -> AlmacenDeArtefactos:
    yield AlmacenDeArtefactos(sesion_pg, settings_artefactos, username=USUARIO)
    await sesion_pg.rollback()


async def fila_por_id(sesion: AsyncSession, artefacto_id: str | None) -> FilaArtefacto | None:
    """La fila del artefacto que acaba de crear la prueba (**no** «la primera de la tabla»).

    La tabla `artefacto` es **compartida**: cualquier artefacto real (un gráfico pedido por un
    usuario, otro script) convive con el de la prueba. Buscar «el primero» hacía que estas pruebas
    fallaran en cuanto existía un artefacto ajeno —y fallaba el mensaje, no el código—, así que se
    busca **por identificador** (D63: cada prueba acota su propio estado).
    """
    assert artefacto_id is not None
    return (
        (
            await sesion.execute(
                select(FilaArtefacto).where(FilaArtefacto.id == uuid.UUID(str(artefacto_id)))
            )
        )
        .scalars()
        .first()
    )


class TestGuardar:
    """El contenido en disco y la propiedad en la base."""

    async def test_escribe_archivo_y_fila(
        self, almacen: AlmacenDeArtefactos, settings_artefactos: Settings
    ) -> None:
        artefacto = await almacen.guardar(
            b"cod_form,total\n1092,36\n", kind="file", mime="text/csv", titulo="Conteo"
        )

        fila = await fila_por_id(almacen.sesion, artefacto.id)
        assert fila is not None
        assert fila.username == USUARIO
        assert fila.kind == "file" and fila.mime == "text/csv"
        assert fila.bytes == len(b"cod_form,total\n1092,36\n")
        assert (Path(settings_artefactos.artifacts_dir) / fila.ruta).is_file()
        assert artefacto.url == f"/v1/artifacts/{fila.id}"

    async def test_se_ata_a_la_conversacion(
        self, sesion_pg: AsyncSession, settings_artefactos: Settings
    ) -> None:
        conversacion_id = await conversacion_repo.crear_conversacion(
            sesion_pg, USUARIO, cod_form_defecto=1092
        )
        almacen = AlmacenDeArtefactos(sesion_pg, settings_artefactos, username=USUARIO)

        artefacto = await almacen.guardar(
            b"x", kind="file", mime="text/plain", conversacion_id=conversacion_id
        )

        fila = await fila_por_id(sesion_pg, artefacto.id)
        assert fila is not None and fila.conversacion_id == conversacion_id

    async def test_cada_artefacto_tiene_su_archivo(
        self, almacen: AlmacenDeArtefactos, settings_artefactos: Settings
    ) -> None:
        """Nada de nombres compartidos: dos artefactos con el mismo título no se pisan."""
        primero = await almacen.guardar(b"uno", kind="file", mime="text/plain", titulo="Igual")
        segundo = await almacen.guardar(b"dos", kind="file", mime="text/plain", titulo="Igual")

        filas = [
            await fila_por_id(almacen.sesion, artefacto.id) for artefacto in (primero, segundo)
        ]
        assert all(fila is not None for fila in filas)
        rutas = {fila.ruta for fila in filas if fila is not None}
        assert len(rutas) == 2
        assert primero.id != segundo.id
        assert (Path(settings_artefactos.artifacts_dir) / rutas.pop()).is_file()


class TestAbrir:
    """Quién puede descargar qué."""

    async def test_el_dueno_lo_descarga(self, almacen: AlmacenDeArtefactos) -> None:
        artefacto = await almacen.guardar(b"contenido", kind="file", mime="text/plain")

        fila, ruta = await almacen.abrir(artefacto.id)

        assert fila.username == USUARIO
        assert ruta.read_bytes() == b"contenido"

    async def test_otro_usuario_no_lo_descarga(
        self, sesion_pg: AsyncSession, settings_artefactos: Settings, almacen: AlmacenDeArtefactos
    ) -> None:
        """No ofrece una respuesta distinta de la de un identificador inventado."""
        artefacto = await almacen.guardar(b"privado", kind="file", mime="text/plain")
        intruso = AlmacenDeArtefactos(sesion_pg, settings_artefactos, username=OTRO)

        with pytest.raises(NoEncontrado):
            await intruso.abrir(artefacto.id)

    async def test_un_identificador_inexistente_no_se_distingue(
        self, almacen: AlmacenDeArtefactos
    ) -> None:
        with pytest.raises(NoEncontrado):
            await almacen.abrir(uuid.uuid4())

    async def test_un_artefacto_caducado_no_se_descarga(
        self, almacen: AlmacenDeArtefactos, settings_artefactos: Settings
    ) -> None:
        artefacto = await almacen.guardar(b"viejo", kind="file", mime="text/plain")
        ayer = datetime.now(UTC) - timedelta(days=1)
        await almacen.sesion.execute(
            FilaArtefacto.__table__.update()
            .where(FilaArtefacto.id == uuid.UUID(str(artefacto.id)))
            .values(expira_en=ayer)
        )

        with pytest.raises(NoEncontrado):
            await almacen.abrir(artefacto.id)

    async def test_un_archivo_borrado_a_mano_no_revienta(
        self, almacen: AlmacenDeArtefactos, settings_artefactos: Settings
    ) -> None:
        """Si alguien borra el archivo del disco, la respuesta sigue siendo 404."""
        artefacto = await almacen.guardar(b"x", kind="file", mime="text/plain")
        _, ruta = await almacen.abrir(artefacto.id)
        ruta.unlink()

        with pytest.raises(NoEncontrado):
            await almacen.abrir(artefacto.id)

    async def test_una_ruta_manipulada_en_la_base_no_lee_fuera(
        self, almacen: AlmacenDeArtefactos, settings_artefactos: Settings
    ) -> None:
        """Defensa en profundidad: `ruta` es un dato de la base y podría estar manipulado."""
        artefacto = await almacen.guardar(b"x", kind="file", mime="text/plain")
        await almacen.sesion.execute(
            FilaArtefacto.__table__.update()
            .where(FilaArtefacto.id == uuid.UUID(str(artefacto.id)))
            .values(ruta="../../../etc/passwd")
        )

        with pytest.raises(NoEncontrado):
            await almacen.abrir(artefacto.id)


class TestLimpieza:
    """`expirados` borra las filas caducadas y devuelve lo que hay que borrar del disco."""

    async def test_borra_las_filas_caducadas(
        self, sesion_pg: AsyncSession, settings_artefactos: Settings, almacen: AlmacenDeArtefactos
    ) -> None:
        caducado = await almacen.guardar(b"viejo", kind="file", mime="text/plain")
        vigente = await almacen.guardar(b"nuevo", kind="file", mime="text/plain")
        ayer = datetime.now(UTC) - timedelta(days=1)
        await sesion_pg.execute(
            FilaArtefacto.__table__.update()
            .where(FilaArtefacto.id == uuid.UUID(str(caducado.id)))
            .values(expira_en=ayer)
        )

        rutas = await store.expirados(sesion_pg)

        nombres = {ruta.name for ruta in rutas}
        assert caducado.id is not None
        assert len(nombres) >= 1
        with pytest.raises(NoEncontrado):
            await almacen.abrir(caducado.id)
        # El vigente sigue disponible.
        await almacen.abrir(vigente.id)

    async def test_no_toca_lo_que_no_caduca(
        self, sesion_pg: AsyncSession, almacen: AlmacenDeArtefactos
    ) -> None:
        artefacto = await almacen.guardar(b"x", kind="file", mime="text/plain", ttl_horas=0)

        fila = await fila_por_id(sesion_pg, artefacto.id)
        assert fila is not None and fila.expira_en is None

        # `expirados` recorre **toda** la tabla, así que lo que se comprueba es que este artefacto
        # no está entre los caducados —no que no haya ninguno (D63: la tabla es compartida)—.
        rutas = {ruta.name for ruta in await store.expirados(sesion_pg)}
        assert fila.ruta not in rutas
        await almacen.abrir(artefacto.id)


class TestPurga:
    """La tarea de limpieza (T8.6): borra el archivo caducado **y** su fila.

    Que un artefacto caducado ya no se sirva no basta: si nada lo borra, los PNG y sus cifras se
    quedan en el disco para siempre. Aquí se comprueba el borrado real y la defensa en profundidad
    (que `ruta` es un dato de la base y no puede llevar la limpieza fuera del directorio).
    """

    async def test_borra_el_archivo_y_la_fila_del_caducado(
        self, sesion_pg: AsyncSession, settings_artefactos: Settings, almacen: AlmacenDeArtefactos
    ) -> None:
        caducado = await almacen.guardar(b"viejo", kind="file", mime="text/plain")
        vigente = await almacen.guardar(b"nuevo", kind="file", mime="text/plain")
        _, ruta_caducada = await almacen.abrir(caducado.id)
        _, ruta_vigente = await almacen.abrir(vigente.id)

        ayer = datetime.now(UTC) - timedelta(days=1)
        await sesion_pg.execute(
            FilaArtefacto.__table__.update()
            .where(FilaArtefacto.id == uuid.UUID(str(caducado.id)))
            .values(expira_en=ayer)
        )

        resumen = await purgar_caducados(sesion_pg, settings_artefactos)

        assert resumen.pendientes == ()
        assert resumen.archivos >= 1
        assert not ruta_caducada.exists()
        assert ruta_vigente.is_file()
        with pytest.raises(NoEncontrado):
            await almacen.abrir(caducado.id)
        await almacen.abrir(vigente.id)

    async def test_un_enlace_que_apunta_fuera_no_se_borra(
        self,
        sesion_pg: AsyncSession,
        settings_artefactos: Settings,
        almacen: AlmacenDeArtefactos,
        tmp_path: Path,
    ) -> None:
        """`ruta` viene de la base: si el archivo apunta al exterior, la limpieza no lo sigue."""
        artefacto = await almacen.guardar(b"x", kind="file", mime="text/plain")
        _, ruta = await almacen.abrir(artefacto.id)
        ajeno = tmp_path.parent / "ajeno-no-borrar.txt"
        ajeno.write_text("no tocar", encoding="utf-8")
        ruta.unlink()
        try:
            ruta.symlink_to(ajeno)
        except OSError:
            pytest.skip("el entorno no permite crear enlaces simbólicos")

        ayer = datetime.now(UTC) - timedelta(days=1)
        await sesion_pg.execute(
            FilaArtefacto.__table__.update()
            .where(FilaArtefacto.id == uuid.UUID(str(artefacto.id)))
            .values(expira_en=ayer)
        )

        resumen = await purgar_caducados(sesion_pg, settings_artefactos)

        assert ajeno.read_text(encoding="utf-8") == "no tocar"
        assert ruta.name in resumen.pendientes
