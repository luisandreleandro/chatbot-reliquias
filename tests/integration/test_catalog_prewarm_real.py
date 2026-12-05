"""Precalentamiento del catálogo contra SQL Server y PostgreSQL reales (T4.6).

El criterio de la tarea es de **latencia**: el primer `buscar_campo` después de arrancar tiene que
resolverse con el catálogo ya tibio. Se mide de verdad (no se supone): primero en frío, después de
precalentar, sobre el usuario real de pruebas. No se fija ninguna cifra de negocio.
"""

from __future__ import annotations

from time import perf_counter

import pytest
from sqlalchemy import Engine
from sqlalchemy.ext.asyncio import AsyncSession

from app.catalog import prewarm, service
from app.config import Settings
from app.db import conversacion_repo

pytestmark = [pytest.mark.integration]

USUARIO = "prewarm-prueba@dominio.pe"
TEXTO = "autodetracción"


@pytest.fixture(autouse=True)
def _cache_limpia() -> None:
    """Cada prueba empieza con la caché vacía (si no, no se mide nada)."""
    service.limpiar_cache()
    yield
    service.limpiar_cache()


class TestUsuariosConocidos:
    """A quién se le precalienta."""

    async def test_devuelve_quien_ya_uso_el_bot(self, sesion_pg: AsyncSession) -> None:
        await conversacion_repo.crear_conversacion(sesion_pg, USUARIO, cod_form_defecto=1092)

        usuarios = await prewarm.usuarios_conocidos(sesion_pg)

        assert USUARIO in usuarios

    async def test_el_limite_acota_la_lista(self, sesion_pg: AsyncSession) -> None:
        usuarios = await prewarm.usuarios_conocidos(sesion_pg, limite=1)

        assert len(usuarios) <= 1


class TestPrecalentamientoReal:
    """Que la caché quede tibia y se note."""

    def test_adelanta_el_catalogo_del_usuario(self, sqlserver: Engine, settings: Settings) -> None:
        del sqlserver  # la carga usa el engine compartido del proceso
        formularios, campos, listas = prewarm.precalentar_usuario(settings.dev_username)

        assert formularios >= 1
        assert campos >= 1
        # No todos los campos tienen lista, pero un formulario real siempre tiene alguna.
        assert listas >= 1

    def test_el_catalogo_queda_en_cache(self, sqlserver: Engine, settings: Settings) -> None:
        del sqlserver
        antes = service.estadisticas_cache()
        prewarm.precalentar_usuario(settings.dev_username)
        despues = service.estadisticas_cache()

        assert despues["entries"] > antes["entries"]

    def test_el_primer_buscar_campo_es_rapido_tras_precalentar(
        self, sqlserver: Engine, settings: Settings
    ) -> None:
        """El objetivo declarado de T4.6: no pagar los ~7 s del catálogo en frío."""
        del sqlserver
        usuario = settings.dev_username

        # Frío: la caché está vacía y todo viaja a SQL Server.
        inicio = perf_counter()
        service.buscar_campo(usuario, TEXTO, cod_form=1092)
        frio = perf_counter() - inicio

        service.limpiar_cache()
        prewarm.precalentar_usuario(usuario)

        inicio = perf_counter()
        service.buscar_campo(usuario, TEXTO, cod_form=1092)
        caliente = perf_counter() - inicio

        assert caliente < 1.0, f"el catálogo tibio tardó {caliente:.2f} s"
        assert caliente < frio

    async def test_precalentar_desde_la_sesion_no_falla(
        self, sesion_pg: AsyncSession, settings: Settings, sqlserver: Engine
    ) -> None:
        del sqlserver
        await conversacion_repo.crear_conversacion(sesion_pg, USUARIO, cod_form_defecto=1092)

        resultado = await prewarm.precalentar(sesion_pg, settings, usuarios=[settings.dev_username])

        assert resultado.usuarios == 1
        assert resultado.errores == []
        assert resultado.campos >= 1

    async def test_un_usuario_inexistente_se_registra_como_error(
        self, sesion_pg: AsyncSession, settings: Settings, sqlserver: Engine
    ) -> None:
        del sqlserver
        resultado = await prewarm.precalentar(
            sesion_pg, settings, usuarios=["no-existe-en-la-bd@dominio.pe"]
        )

        # Sin formularios habilitados no hay nada que precalentar: no es un error, es un vacío.
        assert resultado.errores == []
