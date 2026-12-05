"""Mantenimiento periódico del arranque (T8.6).

Sale de la revisión de cierre: `cerrar_sesiones_inactivas` estaba **escrita, probada y sin llamar**
—su propio docstring decía que la invocaba el `lifespan`, y no era verdad—, así que la mitad
automática de la memoria de largo plazo (resúmenes y preferencias al cerrar la sesión) **nunca
ocurría** en producción. Y los artefactos caducados se acumulaban en el volumen.

Lo que se prueba aquí es lo que puede volver a romperse en silencio:

- que una pasada **llama** a las dos tareas (la de memoria y la de artefactos);
- que un fallo del mantenimiento **no** tumba el servicio ni impide la tarea siguiente;
- que el bucle **no** corre si está desactivado, y que al cancelarlo no deja nada colgando.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest

from app import main as modulo_main
from app.artifacts.maintenance import ResumenDePurga
from app.config import get_settings
from app.memory.maintenance import ResultadoDeMantenimiento

pytestmark = [pytest.mark.unit]


class _ClienteFalso:
    """Cliente del LLM con lo mínimo que mira el mantenimiento."""

    configurado = True


@pytest.fixture(name="llamadas")
def fixture_llamadas(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Sustituye la sesión de PostgreSQL y las dos tareas, y anota qué se llamó."""
    registro: dict[str, Any] = {"sesiones": 0, "memoria": 0, "arte": 0}

    @asynccontextmanager
    async def sesion_falsa(_settings: Any = None) -> AsyncIterator[object]:
        registro["sesiones"] += 1
        yield object()

    async def cerrar_falso(sesion: Any, settings: Any, **kwargs: Any) -> ResultadoDeMantenimiento:
        registro["memoria"] += 1
        registro["kwargs"] = kwargs
        return ResultadoDeMantenimiento(cerradas=2, entradas=1)

    async def purgar_falso(sesion: Any, settings: Any) -> ResumenDePurga:
        registro["arte"] += 1
        return ResumenDePurga(archivos=3)

    monkeypatch.setattr(modulo_main, "sesion_de_pg", sesion_falsa)
    monkeypatch.setattr(
        modulo_main.mantenimiento_de_memoria, "cerrar_sesiones_inactivas", cerrar_falso
    )
    monkeypatch.setattr(modulo_main, "purgar_caducados", purgar_falso)
    monkeypatch.setattr(modulo_main, "get_cliente", lambda _settings=None: _ClienteFalso())
    monkeypatch.setattr(modulo_main.embeddings, "get_cliente", lambda _settings=None: object())
    return registro


class TestUnaPasada:
    """`mantenimiento_una_vez`: las dos tareas, en la misma sesión."""

    async def test_cierra_sesiones_y_purga(self, llamadas: dict[str, Any]) -> None:
        await modulo_main.mantenimiento_una_vez(get_settings())

        assert llamadas["sesiones"] >= 1
        assert llamadas["memoria"] == 1
        assert llamadas["arte"] == 1

    async def test_le_pasa_el_cliente_del_modelo_y_los_embeddings(
        self, llamadas: dict[str, Any]
    ) -> None:
        """Sin cliente no hay resumen: la memoria de largo plazo se quedaría sin su mitad."""
        await modulo_main.mantenimiento_una_vez(get_settings())

        kwargs = llamadas["kwargs"]
        assert kwargs["cliente"] is not None and kwargs["cliente"].configurado is True
        assert kwargs["embeddings"] is not None

    async def test_sin_modelo_configurado_no_se_pasa_cliente(
        self, llamadas: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Un cliente a medio configurar fallaría dentro y dejaría el cierre a medias."""

        class _SinConfigurar:
            configurado = False

        monkeypatch.setattr(modulo_main, "get_cliente", lambda _settings=None: _SinConfigurar())

        await modulo_main.mantenimiento_una_vez(get_settings())

        assert llamadas["kwargs"]["cliente"] is None

    async def test_un_fallo_de_la_memoria_no_impide_purgar(
        self, llamadas: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Son tareas independientes: que el modelo falle no puede dejar el disco sin limpiar."""

        async def explota(*_: Any, **__: Any) -> None:
            raise RuntimeError("el modelo no responde")

        monkeypatch.setattr(
            modulo_main.mantenimiento_de_memoria, "cerrar_sesiones_inactivas", explota
        )

        await modulo_main.mantenimiento_una_vez(get_settings())  # no propaga

        assert llamadas["arte"] == 1

    async def test_una_base_caida_se_anota_y_se_sigue(
        self, llamadas: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        @asynccontextmanager
        async def sesion_rota(_settings: Any = None) -> AsyncIterator[object]:
            raise RuntimeError("PostgreSQL no responde")
            yield object()  # pragma: no cover - nunca se alcanza

        monkeypatch.setattr(modulo_main, "sesion_de_pg", sesion_rota)

        await modulo_main.mantenimiento_una_vez(get_settings())  # no propaga


class TestBucle:
    """`_mantenimiento_periodico`: se puede desactivar y se cancela limpio."""

    async def test_desactivado_no_hace_nada(self, llamadas: dict[str, Any]) -> None:
        ajustes = get_settings().model_copy(update={"maintenance_minutes": 0})

        await asyncio.wait_for(modulo_main._mantenimiento_periodico(ajustes), timeout=1)

        assert llamadas["memoria"] == 0 and llamadas["arte"] == 0

    async def test_se_cancela_sin_dejar_tarea_colgando(self, llamadas: dict[str, Any]) -> None:
        ajustes = get_settings().model_copy(update={"maintenance_minutes": 60})

        tarea = asyncio.create_task(modulo_main._mantenimiento_periodico(ajustes))
        await asyncio.sleep(0)  # deja que arranque y se quede dormida
        tarea.cancel()
        with pytest.raises(asyncio.CancelledError):
            await tarea

        assert llamadas["memoria"] == 0  # aún no le tocaba
