"""Tools de memoria: `recordar` y `olvidar` (T4.2c).

Se usa una memoria de mentira en el `ToolContext`: lo que se comprueba es el contrato de las tools
(códigos de error, qué piden a la memoria y qué texto devuelven al modelo), no la persistencia
(que se verifica en `tests/integration/test_memory_long_term.py`).
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.config import Settings
from app.memory.long_term import EntradaDeMemoria
from app.security.gate import FormularioInfo, UserContext
from app.tools.base import EstadoDeTurno, ToolContext
from app.tools.memory.olvidar import OlvidarTool
from app.tools.memory.recordar import CODIGO_MEMORIA_NO_DISPONIBLE, RecordarTool
from app.tools.registry import ToolRegistry

USUARIO = "mleandro@hypergis.pe"
FORMULARIO = 1092


class MemoriaFalsa:
    """Doble de la memoria de largo plazo."""

    def __init__(self, *, existentes: list[EntradaDeMemoria] | None = None) -> None:
        self.guardadas: list[dict[str, Any]] = []
        self.borradas: list[uuid.UUID] = []
        self.existentes = existentes or []

    async def recordar(self, texto: str, **kwargs: Any) -> EntradaDeMemoria | None:
        limpio = " ".join(texto.split())
        if not limpio:
            return None
        self.guardadas.append({"texto": limpio, **kwargs})
        return EntradaDeMemoria(
            id=uuid.uuid4(), tipo=kwargs.get("tipo", "hecho"), texto=limpio, importancia=1
        )

    async def olvidar(self, *, ids: list[uuid.UUID] | None = None) -> int:
        if ids is None:
            borradas = len(self.existentes)
            self.existentes = []
            return borradas
        self.borradas.extend(ids)
        return len(ids)

    async def listar(self, **_: Any) -> list[EntradaDeMemoria]:
        return list(self.existentes)

    async def recuperar(self, consulta: str, **_: Any) -> list[EntradaDeMemoria]:
        return [entrada for entrada in self.existentes if consulta.lower() in entrada.texto.lower()]


@pytest.fixture
def settings() -> Settings:
    return Settings(  # type: ignore[arg-type]
        _env_file=None,  # type: ignore[call-arg]
        JWT_KEY="clave-de-prueba",
        TOOLS_ENABLED="data,memory",
        MEMORY_ENABLED=True,
    )


@pytest.fixture
def contexto(settings: Settings) -> ToolContext:
    """Contexto de turno del usuario, con la memoria sustituible por un doble."""
    permitidos = (FormularioInfo(cod_form=FORMULARIO, nombre="Registro", prefijo="COM1"),)
    return ToolContext(
        username=USUARIO,
        user_context=UserContext(username=USUARIO, es_aprobador=False, formularios=permitidos),
        settings=settings,
        estado=EstadoDeTurno(),
        request_id="prueba-memoria",
    )


@pytest.fixture
def registro() -> ToolRegistry:
    reg = ToolRegistry(capacidades=("data", "memory"), auditoria=lambda _: None)
    reg.registrar(RecordarTool())
    reg.registrar(OlvidarTool())
    return reg


async def _ejecutar(
    registro: ToolRegistry, ctx: ToolContext, nombre: str, **argumentos: object
) -> Any:
    return await registro.ejecutar(nombre, ctx, argumentos)


class TestRecordar:
    """Guardar memoria a petición del usuario."""

    async def test_guarda_el_texto_con_su_tipo(
        self, registro: ToolRegistry, contexto: ToolContext
    ) -> None:
        memoria = MemoriaFalsa()
        contexto.memoria = memoria  # type: ignore[assignment]

        resultado = await _ejecutar(
            registro, contexto, "recordar", texto="Prefiere el formulario 1092", tipo="preferencia"
        )

        assert resultado.ok is True
        assert memoria.guardadas[0]["texto"] == "Prefiere el formulario 1092"
        assert memoria.guardadas[0]["tipo"] == "preferencia"
        assert resultado.texto == "Lo recordaré: Prefiere el formulario 1092"

    async def test_sin_memoria_en_el_contexto_falla_claro(
        self, registro: ToolRegistry, contexto: ToolContext
    ) -> None:
        contexto.memoria = None

        resultado = await _ejecutar(registro, contexto, "recordar", texto="algo")

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == CODIGO_MEMORIA_NO_DISPONIBLE

    async def test_un_texto_vacio_no_guarda_nada(
        self, registro: ToolRegistry, contexto: ToolContext
    ) -> None:
        contexto.memoria = MemoriaFalsa()  # type: ignore[assignment]

        resultado = await _ejecutar(registro, contexto, "recordar", texto="   ")

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == "ARGUMENTO_INVALIDO"

    async def test_rechaza_tipos_inventados_por_el_modelo(
        self, registro: ToolRegistry, contexto: ToolContext
    ) -> None:
        contexto.memoria = MemoriaFalsa()  # type: ignore[assignment]

        resultado = await _ejecutar(registro, contexto, "recordar", texto="algo", tipo="cotilleo")

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == "ARGUMENTOS_INVALIDOS"


class TestOlvidar:
    """Borrar memoria: por identificador o por texto."""

    def _entrada(self, texto: str) -> EntradaDeMemoria:
        return EntradaDeMemoria(id=uuid.uuid4(), tipo="hecho", texto=texto)

    async def test_borra_por_identificador(
        self, registro: ToolRegistry, contexto: ToolContext
    ) -> None:
        entrada = self._entrada("Prefiere el 1092")
        memoria = MemoriaFalsa(existentes=[entrada])
        contexto.memoria = memoria  # type: ignore[assignment]

        resultado = await _ejecutar(registro, contexto, "olvidar", id=str(entrada.id))

        assert resultado.ok is True
        assert memoria.borradas == [entrada.id]
        assert "ya no lo tendré en cuenta" in (resultado.texto or "")

    async def test_borra_por_texto(self, registro: ToolRegistry, contexto: ToolContext) -> None:
        entrada = self._entrada("Prefiere el formulario 1092")
        memoria = MemoriaFalsa(existentes=[entrada])
        contexto.memoria = memoria  # type: ignore[assignment]

        resultado = await _ejecutar(registro, contexto, "olvidar", texto="1092")

        assert resultado.ok is True
        assert memoria.borradas == [entrada.id]
        assert resultado.meta["rows"] == 1

    async def test_sin_coincidencias_lo_dice(
        self, registro: ToolRegistry, contexto: ToolContext
    ) -> None:
        contexto.memoria = MemoriaFalsa()  # type: ignore[assignment]

        resultado = await _ejecutar(registro, contexto, "olvidar", texto="no existe")

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == "NO_ENCONTRADO"

    async def test_un_identificador_invalido_no_borra_nada(
        self, registro: ToolRegistry, contexto: ToolContext
    ) -> None:
        memoria = MemoriaFalsa()
        contexto.memoria = memoria  # type: ignore[assignment]

        resultado = await _ejecutar(registro, contexto, "olvidar", id="no-es-un-uuid")

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == "ARGUMENTO_INVALIDO"
        assert memoria.borradas == []

    async def test_sin_pistas_ofrece_lo_guardado(
        self, registro: ToolRegistry, contexto: ToolContext
    ) -> None:
        """Si el usuario dice «olvídalo» sin decir qué, hay que enseñarle la lista."""
        entrada = self._entrada("Prefiere el 1092")
        contexto.memoria = MemoriaFalsa(existentes=[entrada])  # type: ignore[assignment]

        resultado = await _ejecutar(registro, contexto, "olvidar")

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == "ARGUMENTO_INVALIDO"
        assert str(entrada.id) in resultado.error.suggestions[0]

    async def test_sin_memoria_en_el_contexto_falla_claro(
        self, registro: ToolRegistry, contexto: ToolContext
    ) -> None:
        contexto.memoria = None

        resultado = await _ejecutar(registro, contexto, "olvidar", texto="algo")

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == CODIGO_MEMORIA_NO_DISPONIBLE


class TestRegistro:
    """Las tools de memoria se ofrecen solo si la capacidad está habilitada."""

    def test_registradas_con_capacidad_de_memoria(self) -> None:
        assert RecordarTool.capability == "memory"
        assert OlvidarTool.capability == "memory"

    def test_no_se_ofrecen_sin_la_capacidad(self) -> None:
        reg = ToolRegistry(capacidades=("data",), auditoria=lambda _: None)
        reg.registrar(RecordarTool())

        assert reg.disponibles() == []
        assert reg.esquemas_openai() == []
