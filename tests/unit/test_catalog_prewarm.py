"""Precalentamiento del catálogo: comportamiento sin tocar servicios (T4.6).

Lo que se prueba aquí es que el precalentamiento **nunca** puede impedir que el bot arranque o
responda: si un usuario falla, los demás siguen; si está apagado por configuración, no hace nada.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from app.catalog import prewarm
from app.config import Settings


@pytest.fixture
def settings() -> Settings:
    return Settings(  # type: ignore[arg-type]
        _env_file=None,  # type: ignore[call-arg]
        JWT_KEY="clave-de-prueba",
        PREWARM_ENABLED=True,
        PREWARM_USUARIOS=3,
    )


@pytest.fixture
def llamadas(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """Sustituye la carga real por un registro de a quién se le precalentó."""
    usuarios: list[str] = []

    def _falso(username: str) -> tuple[int, int, int]:
        usuarios.append(username)
        return 2, 10, 3

    monkeypatch.setattr(prewarm, "precalentar_usuario", _falso)
    yield usuarios


class TestPrecalentamiento:
    """Agregación de resultados y tolerancia a fallos."""

    async def test_cuenta_lo_que_adelanta(self, settings: Settings, llamadas: list[str]) -> None:
        resultado = await prewarm.precalentar(None, settings, usuarios=["a@d.pe", "b@d.pe"])

        assert llamadas == ["a@d.pe", "b@d.pe"]
        assert (resultado.usuarios, resultado.formularios, resultado.campos, resultado.listas) == (
            2,
            4,
            20,
            6,
        )
        assert resultado.segundos >= 0
        assert resultado.errores == []

    async def test_apagado_no_hace_nada(self, settings: Settings, llamadas: list[str]) -> None:
        apagado = settings.model_copy(update={"prewarm_enabled": False})

        resultado = await prewarm.precalentar(None, apagado, usuarios=["a@d.pe"])

        assert llamadas == []
        assert resultado.usuarios == 0

    async def test_un_usuario_que_falla_no_frena_a_los_demas(
        self, settings: Settings, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Si SQL Server falla para un usuario, el resto se precalienta igual."""
        vistos: list[str] = []

        def _falso(username: str) -> tuple[int, int, int]:
            vistos.append(username)
            if username == "roto@d.pe":
                raise RuntimeError("la BD no responde")
            return 1, 1, 0

        monkeypatch.setattr(prewarm, "precalentar_usuario", _falso)

        resultado = await prewarm.precalentar(None, settings, usuarios=["roto@d.pe", "sano@d.pe"])

        assert vistos == ["roto@d.pe", "sano@d.pe"]
        assert resultado.usuarios == 1
        assert len(resultado.errores) == 1
        assert "roto@d.pe" in resultado.errores[0]

    async def test_sin_sesion_ni_usuarios_no_hace_nada(self, settings: Settings) -> None:
        resultado = await prewarm.precalentar(None, settings)

        assert resultado.usuarios == 0

    async def test_usa_los_usuarios_conocidos_si_no_se_indican(
        self, settings: Settings, llamadas: list[str]
    ) -> None:
        """Por defecto se precalienta a quien ya ha usado el bot (no a toda la plantilla)."""

        class Resultado:
            def scalars(self) -> list[str]:
                return ["conocido@d.pe"]

        class Sesion:
            async def execute(self, _: object) -> Resultado:
                return Resultado()

        resultado = await prewarm.precalentar(Sesion(), settings)  # type: ignore[arg-type]

        assert llamadas == ["conocido@d.pe"]
        assert resultado.usuarios == 1
