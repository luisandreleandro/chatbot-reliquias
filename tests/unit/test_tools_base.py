"""Pruebas unitarias del contrato y el registro de tools (T3.1).

No tocan el runtime, ni SQL Server, ni el LLM: registran una tool de mentira y comprueban el
comportamiento del registro (validación, filtrado por capacidad, auditoría y medición).
"""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest
from pydantic import ValidationError

from app.catalog.service import FormularioInfo
from app.config import Settings
from app.security.gate import UserContext
from app.tools.base import (
    CODIGO_ARGUMENTOS_INVALIDOS,
    CODIGO_ERROR_INTERNO,
    CODIGO_NO_HABILITADA,
    CODIGO_TOOL_DESCONOCIDA,
    ArgumentosDeTool,
    Artefacto,
    EstadoDeTurno,
    Tool,
    ToolContext,
    ToolResult,
)
from app.tools.registry import (
    REGISTRO_POR_DEFECTO,
    EntradaDeAuditoria,
    ToolRegistry,
    construir_registro,
    limpiar_registro_por_defecto,
)

USUARIO = "mleandro@hypergis.pe"


# --------------------------------------------------------------------------- dobles de prueba


class ArgsDeEjemplo(ArgumentosDeTool):
    """Argumentos de la tool de prueba."""

    texto: str
    veces: int = 1


class ToolDeEjemplo(Tool[ArgsDeEjemplo]):
    """Tool que no toca nada: sirve para probar el registro."""

    name = "ejemplo"
    description = "Devuelve el texto repetido."
    args_model = ArgsDeEjemplo

    async def run(self, ctx: ToolContext, args: ArgsDeEjemplo) -> ToolResult:
        return ToolResult.exito({"valor": args.texto * args.veces}, filas=args.veces)


class ToolQueRevienta(Tool[ArgsDeEjemplo]):
    """Tool que lanza una excepción: el registro debe contenerla."""

    name = "revienta"
    description = "Falla siempre."
    args_model = ArgsDeEjemplo

    async def run(self, ctx: ToolContext, args: ArgsDeEjemplo) -> ToolResult:
        raise RuntimeError("fallo interno con detalle sensible")


class ToolDeGraficos(Tool[ArgsDeEjemplo]):
    """Tool de otra capacidad: no debe ofrecerse si `chart.create` está deshabilitada."""

    name = "grafico"
    description = "Crea un gráfico (Fase 9)."
    args_model = ArgsDeEjemplo
    capability = "chart.create"

    async def run(self, ctx: ToolContext, args: ArgsDeEjemplo) -> ToolResult:
        return ToolResult.exito(
            {"spec": {}}, artifacts=[Artefacto(kind="chart", mime="image/png", titulo="t")]
        )


@pytest.fixture
def settings() -> Settings:
    return Settings(  # type: ignore[arg-type]
        _env_file=None,  # type: ignore[call-arg]
        JWT_KEY="clave-de-prueba",
        TOOLS_ENABLED="data",
    )


@pytest.fixture
def contexto(settings: Settings) -> ToolContext:
    """Contexto de turno con un formulario habilitado (1092) para las tools de datos."""
    permitidos = (FormularioInfo(cod_form=1092, nombre="Registro de Comprobantes", prefijo="COM1"),)
    return ToolContext(
        username=USUARIO,
        user_context=UserContext(username=USUARIO, es_aprobador=False, formularios=permitidos),
        settings=settings,
        request_id="req-1",
    )


@pytest.fixture
def auditoria() -> list[EntradaDeAuditoria]:
    return []


@pytest.fixture
def registro(auditoria: list[EntradaDeAuditoria]) -> ToolRegistry:
    return ToolRegistry(capacidades=("data",), auditoria=auditoria.append)


# --------------------------------------------------------------------------- el contrato


class TestContratoDeTool:
    """Lo que toda tool debe declarar y cómo se convierte en esquema para el LLM."""

    def test_el_esquema_tiene_la_forma_de_function_calling(self) -> None:
        esquema = ToolDeEjemplo().esquema_openai()

        assert esquema["type"] == "function"
        assert esquema["function"]["name"] == "ejemplo"
        assert esquema["function"]["description"] == "Devuelve el texto repetido."
        assert esquema["function"]["parameters"]["type"] == "object"

    def test_los_argumentos_no_admiten_claves_extra(self) -> None:
        """`additionalProperties: false`: si el LLM se inventa un parámetro, falla."""
        parametros = ToolDeEjemplo().esquema_openai()["function"]["parameters"]

        assert parametros["additionalProperties"] is False
        assert "texto" in parametros["properties"]

    def test_los_argumentos_extra_se_rechazan(self) -> None:
        with pytest.raises(ValidationError):
            ArgsDeEjemplo(texto="hola", username="otro@dominio.pe")  # type: ignore[call-arg]

    def test_no_se_puede_instanciar_una_tool_sin_run(self) -> None:
        class Incompleta(Tool[ArgumentosDeTool]):
            name = "incompleta"
            description = "No implementa run."

        with pytest.raises(TypeError):
            Incompleta()  # type: ignore[abstract]


class TestToolResult:
    """Forma del JSON que recibe el LLM."""

    def test_exito(self) -> None:
        documento = ToolResult.exito({"n": 1}, texto="uno", filas=3).como_documento()

        assert documento == {"ok": True, "data": {"n": 1}, "meta": {"rows": 3}, "texto": "uno"}

    def test_fallo_no_lleva_data_ni_claves_vacias(self) -> None:
        documento = ToolResult.fallo(
            "NO_ENCONTRADO", "No hay datos.", suggestions=["uno"]
        ).como_documento()

        assert documento["ok"] is False
        assert documento["data"] is None
        assert documento["error"] == {
            "code": "NO_ENCONTRADO",
            "message": "No hay datos.",
            "suggestions": ["uno"],
        }
        assert "artifacts" not in documento
        assert "result_ref" not in documento

    def test_los_artefactos_se_exponen(self) -> None:
        resultado = ToolResult.exito(
            {}, artifacts=[Artefacto(kind="chart", mime="image/png", titulo="Gráfico", id="a1")]
        )

        assert resultado.como_documento()["artifacts"][0]["kind"] == "chart"


class TestEstadoDeTurno:
    """El estado de trabajo del turno permite repetir el contexto («¿y en MEDIO AMBIENTE?»)."""

    def test_guarda_resultados_por_referencia(self) -> None:
        estado = EstadoDeTurno(cod_form=1121, correlativo="CHV0000000001")

        referencia = estado.guardar({"a": 1})

        assert referencia == "r1"
        assert estado.obtener("r1") == {"a": 1}
        assert estado.obtener("r9") is None
        assert (estado.cod_form, estado.correlativo) == (1121, "CHV0000000001")


# --------------------------------------------------------------------------- registro


class TestRegistro:
    """Alta de tools y validaciones del contrato."""

    def test_registra_y_encuentra(self, registro: ToolRegistry) -> None:
        registro.registrar(ToolDeEjemplo())

        assert registro.obtener("ejemplo") is not None
        assert "ejemplo" in registro
        assert registro.nombres() == ["ejemplo"]
        assert len(registro) == 1

    def test_no_admite_duplicados(self, registro: ToolRegistry) -> None:
        registro.registrar(ToolDeEjemplo())

        with pytest.raises(ValueError, match="ya está registrada"):
            registro.registrar(ToolDeEjemplo())

    def test_exige_descripcion(self, registro: ToolRegistry) -> None:
        class SinDescripcion(Tool[ArgsDeEjemplo]):
            name = "sin_descripcion"
            description = ""
            args_model = ArgsDeEjemplo

            async def run(self, ctx: ToolContext, args: ArgsDeEjemplo) -> ToolResult:
                return ToolResult.exito()

        with pytest.raises(ValueError, match="description"):
            registro.registrar(SinDescripcion())

    def test_la_tool_no_puede_ver_al_usuario_en_sus_argumentos(self) -> None:
        """La única fuente del usuario es el `UserContext`, no lo que escriba el LLM."""
        propiedades = ToolDeEjemplo().esquema_openai()["function"]["parameters"]["properties"]

        assert "username" not in propiedades
        assert "userid" not in propiedades
        assert "sql" not in propiedades


class TestFiltradoPorCapacidad:
    """`TOOLS_ENABLED` decide qué ve el LLM."""

    def test_solo_ofrece_las_capacidades_habilitadas(self, registro: ToolRegistry) -> None:
        registro.registrar(ToolDeEjemplo())
        registro.registrar(ToolDeGraficos())

        assert [t.name for t in registro.disponibles()] == ["ejemplo"]
        assert [e["function"]["name"] for e in registro.esquemas_openai()] == ["ejemplo"]
        assert registro.nombres() == ["ejemplo", "grafico"]

    def test_una_tool_deshabilitada_no_se_ejecuta(
        self, registro: ToolRegistry, contexto: ToolContext, auditoria: list[EntradaDeAuditoria]
    ) -> None:
        registro.registrar(ToolDeGraficos())

        resultado = _ejecutar(registro, "grafico", contexto, {"texto": "x"})

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == CODIGO_NO_HABILITADA
        assert auditoria[0].error == CODIGO_NO_HABILITADA

    def test_construir_registro_respeta_tools_enabled(
        self, settings: Settings, auditoria: list[EntradaDeAuditoria]
    ) -> None:
        """El registro del arranque filtra por `TOOLS_ENABLED` del entorno."""
        # El registro global es estado compartido: se vacía para la prueba y **se restaura** al
        # terminar. Si se deja vacío, cualquier prueba posterior que construya el registro se
        # queda sin tools y el resultado depende del orden de ejecución.
        previas = REGISTRO_POR_DEFECTO.todas()
        limpiar_registro_por_defecto()
        REGISTRO_POR_DEFECTO.registrar(ToolDeEjemplo())
        REGISTRO_POR_DEFECTO.registrar(ToolDeGraficos())
        try:
            registro = construir_registro(settings, modulos=[], auditoria=auditoria.append)

            assert registro.nombres() == ["ejemplo", "grafico"]
            assert [t.name for t in registro.disponibles()] == ["ejemplo"]
        finally:
            limpiar_registro_por_defecto()
            REGISTRO_POR_DEFECTO.registrar_todas(previas)


class TestEjecucion:
    """Validación de argumentos, medición, contención de errores y auditoría."""

    def test_ejecuta_con_diccionario(self, registro: ToolRegistry, contexto: ToolContext) -> None:
        registro.registrar(ToolDeEjemplo())

        resultado = _ejecutar(registro, "ejemplo", contexto, {"texto": "ab", "veces": 3})

        assert resultado.ok is True
        assert resultado.data == {"valor": "ababab"}
        assert resultado.meta["rows"] == 3
        assert resultado.meta["tool"] == "ejemplo"
        assert resultado.meta["ms"] >= 0

    def test_ejecuta_con_json_del_llm(self, registro: ToolRegistry, contexto: ToolContext) -> None:
        """El LLM envía los argumentos como texto JSON."""
        registro.registrar(ToolDeEjemplo())

        resultado = _ejecutar(registro, "ejemplo", contexto, json.dumps({"texto": "z"}))

        assert resultado.ok is True
        assert resultado.data == {"valor": "z"}

    def test_sin_argumentos_usa_los_valores_por_defecto(
        self, registro: ToolRegistry, contexto: ToolContext
    ) -> None:
        registro.registrar(ToolDeEjemplo())

        resultado = _ejecutar(registro, "ejemplo", contexto, None)

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == CODIGO_ARGUMENTOS_INVALIDOS

    def test_argumentos_invalidos_devuelven_sugerencias(
        self, registro: ToolRegistry, contexto: ToolContext
    ) -> None:
        registro.registrar(ToolDeEjemplo())

        resultado = _ejecutar(registro, "ejemplo", contexto, {"texto": "a", "inventado": 1})

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == CODIGO_ARGUMENTOS_INVALIDOS
        assert any("inventado" in s for s in resultado.error.suggestions)

    def test_json_mal_formado(self, registro: ToolRegistry, contexto: ToolContext) -> None:
        registro.registrar(ToolDeEjemplo())

        resultado = _ejecutar(registro, "ejemplo", contexto, "{no es json")

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == CODIGO_ARGUMENTOS_INVALIDOS

    def test_tool_desconocida(self, registro: ToolRegistry, contexto: ToolContext) -> None:
        resultado = _ejecutar(registro, "no-existe", contexto, {})

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == CODIGO_TOOL_DESCONOCIDA

    def test_una_excepcion_no_llega_al_llm(
        self, registro: ToolRegistry, contexto: ToolContext
    ) -> None:
        """El registro contiene el error y no filtra el mensaje interno."""
        registro.registrar(ToolQueRevienta())

        resultado = _ejecutar(registro, "revienta", contexto, {"texto": "a"})

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == CODIGO_ERROR_INTERNO
        assert "detalle sensible" not in resultado.error.message
        assert "detalle sensible" not in json.dumps(resultado.como_documento())

    def test_guarda_el_resultado_por_referencia(
        self, registro: ToolRegistry, contexto: ToolContext
    ) -> None:
        """Las tools futuras (gráficos/exportación) reciben la referencia, no las cifras."""
        registro.registrar(ToolDeEjemplo())

        primero = _ejecutar(registro, "ejemplo", contexto, {"texto": "a"})
        segundo = _ejecutar(registro, "ejemplo", contexto, {"texto": "b"})

        assert primero.result_ref == "r1"
        assert segundo.result_ref == "r2"
        assert contexto.estado.obtener("r1") == {"valor": "a"}
        assert primero.como_documento()["result_ref"] == "r1"

    def test_el_fallo_no_guarda_referencia(
        self, registro: ToolRegistry, contexto: ToolContext
    ) -> None:
        resultado = _ejecutar(registro, "ejemplo", contexto, {})

        assert resultado.result_ref is None
        assert contexto.estado.resultados == {}


class TestAuditoria:
    """Cada ejecución deja rastro (en la Fase 4 se persiste en `auditoria_tool`)."""

    def test_audita_el_exito(
        self,
        registro: ToolRegistry,
        contexto: ToolContext,
        auditoria: list[EntradaDeAuditoria],
    ) -> None:
        registro.registrar(ToolDeEjemplo())

        _ejecutar(registro, "ejemplo", contexto, {"texto": "ab", "veces": 2})

        entrada = auditoria[0]
        assert (entrada.tool, entrada.username, entrada.ok) == ("ejemplo", USUARIO, True)
        assert entrada.filas == 2
        assert entrada.error is None
        assert entrada.request_id == "req-1"
        assert entrada.parametros == {"texto": "ab", "veces": 2}

    def test_audita_el_fallo(
        self,
        registro: ToolRegistry,
        contexto: ToolContext,
        auditoria: list[EntradaDeAuditoria],
    ) -> None:
        registro.registrar(ToolQueRevienta())

        _ejecutar(registro, "revienta", contexto, {"texto": "a"})

        assert auditoria[0].ok is False
        assert auditoria[0].error == CODIGO_ERROR_INTERNO

    def test_los_textos_largos_se_recortan(
        self,
        registro: ToolRegistry,
        contexto: ToolContext,
        auditoria: list[EntradaDeAuditoria],
    ) -> None:
        """La auditoría no debe convertirse en un volcado de datos del usuario."""
        registro.registrar(ToolDeEjemplo())

        _ejecutar(registro, "ejemplo", contexto, {"texto": "x" * 500})

        assert len(auditoria[0].parametros["texto"]) <= 201

    def test_una_auditoria_rota_no_rompe_la_tool(self, contexto: ToolContext) -> None:
        def auditoria_rota(entrada: EntradaDeAuditoria) -> None:
            raise RuntimeError("el destino de auditoría está caído")

        registro = ToolRegistry(capacidades=("data",), auditoria=auditoria_rota)
        registro.registrar(ToolDeEjemplo())

        resultado = _ejecutar(registro, "ejemplo", contexto, {"texto": "a"})

        assert resultado.ok is True

    def test_audita_el_formulario_del_turno(
        self,
        registro: ToolRegistry,
        contexto: ToolContext,
        auditoria: list[EntradaDeAuditoria],
    ) -> None:
        registro.registrar(ToolDeEjemplo())
        contexto.estado.cod_form = 1092

        _ejecutar(registro, "ejemplo", contexto, {"texto": "a"})

        assert auditoria[0].cod_form == 1092

    def test_audita_la_conversacion_del_turno(
        self,
        registro: ToolRegistry,
        contexto: ToolContext,
        auditoria: list[EntradaDeAuditoria],
    ) -> None:
        """T4.3: la auditoría se puede atar a la conversación (no la elige el LLM)."""
        registro.registrar(ToolDeEjemplo())
        conversacion_id = uuid.uuid4()
        contexto.conversacion_id = conversacion_id

        _ejecutar(registro, "ejemplo", contexto, {"texto": "a"})

        assert auditoria[0].conversacion_id == conversacion_id

    def test_una_tool_desconocida_tambien_queda_auditada(
        self, registro: ToolRegistry, contexto: ToolContext, auditoria: list[EntradaDeAuditoria]
    ) -> None:
        """Un intento de llamar a algo que no existe es justo lo que interesa registrar."""
        _ejecutar(registro, "no_existe", contexto, {})

        assert auditoria[0].tool == "no_existe"
        assert auditoria[0].error == CODIGO_TOOL_DESCONOCIDA
        assert auditoria[0].request_id == "req-1"


async def _ejecutar_async(
    registro: ToolRegistry,
    nombre: str,
    contexto: ToolContext,
    argumentos: object,
) -> ToolResult:
    """Ejecuta la tool por el registro (como hará el runtime)."""
    return await registro.ejecutar(nombre, contexto, argumentos)  # type: ignore[arg-type]


def _ejecutar(
    registro: ToolRegistry,
    nombre: str,
    contexto: ToolContext,
    argumentos: object,
) -> ToolResult:
    """Llama al registro desde una prueba síncrona (las tools son `async`)."""
    return asyncio.run(_ejecutar_async(registro, nombre, contexto, argumentos))
