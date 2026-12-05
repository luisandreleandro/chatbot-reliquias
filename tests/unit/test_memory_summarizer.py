"""Resumen rodante: prompt, tolerancia a fallos y recorte (T4.2)."""

from __future__ import annotations

from typing import Any

import pytest

from app.llm.client import RespuestaLLM
from app.memory.summarizer import MAX_CARACTERES_RESUMEN, resumir


class ClienteFalso:
    """Cliente del LLM de mentira: devuelve un texto fijo o falla."""

    def __init__(self, contenido: str = "Resumen.", *, error: Exception | None = None) -> None:
        self.contenido = contenido
        self.error = error
        self.llamadas: list[list[dict[str, Any]]] = []
        self.max_tokens: list[int | None] = []

    async def completar(
        self,
        mensajes: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | None = None,
        max_completion_tokens: int | None = None,
    ) -> RespuestaLLM:
        self.llamadas.append(mensajes)
        self.max_tokens.append(max_completion_tokens)
        if self.error is not None:
            raise self.error
        return RespuestaLLM(contenido=self.contenido, finish_reason="stop")


MENSAJES = [
    {"role": "user", "content": "¿Cuántos rechazados hay en el 1092?"},
    {"role": "assistant", "content": "Hay 36 comprobantes rechazados."},
]


class TestResumen:
    """Qué se le pide al modelo y cómo se guarda."""

    async def test_devuelve_el_texto_del_modelo(self) -> None:
        cliente = ClienteFalso("Se consultaron los rechazados del formulario 1092.")

        resumen = await resumir(cliente, MENSAJES)

        assert resumen == "Se consultaron los rechazados del formulario 1092."

    async def test_la_transcripcion_lleva_los_dos_roles(self) -> None:
        cliente = ClienteFalso()

        await resumir(cliente, MENSAJES)

        peticion = cliente.llamadas[0][0]["content"]
        assert "Usuario: ¿Cuántos rechazados hay en el 1092?" in peticion
        assert "Asistente: Hay 36 comprobantes rechazados." in peticion

    async def test_prohibe_guardar_valores_de_registros(self) -> None:
        """D14: la memoria habla de *qué* se preguntó, no de los datos."""
        cliente = ClienteFalso()

        await resumir(cliente, MENSAJES)

        peticion = cliente.llamadas[0][0]["content"]
        assert "Prohibido" in peticion
        assert "valores concretos de los registros" in peticion
        assert "nombres de herramientas" in peticion

    async def test_actualiza_el_resumen_anterior(self) -> None:
        cliente = ClienteFalso()

        await resumir(cliente, MENSAJES, resumen_previo="Antes preguntó por el 1121.")

        peticion = cliente.llamadas[0][0]["content"]
        assert "RESUMEN ANTERIOR" in peticion
        assert "Antes preguntó por el 1121." in peticion

    async def test_recorta_resumenes_larguisimos(self) -> None:
        cliente = ClienteFalso("x" * (MAX_CARACTERES_RESUMEN * 2))

        resumen = await resumir(cliente, MENSAJES)

        assert resumen is not None
        assert len(resumen) <= MAX_CARACTERES_RESUMEN
        assert resumen.endswith("…")

    async def test_pide_pocos_tokens_de_salida(self) -> None:
        """Un resumen no debe costar como una respuesta."""
        cliente = ClienteFalso()

        await resumir(cliente, MENSAJES)

        assert cliente.max_tokens[0] == 400


class TestToleranciaAFallos:
    """El resumen es una mejora: si falla, el turno sigue con el resumen anterior."""

    async def test_un_error_del_modelo_no_propaga(self) -> None:
        cliente = ClienteFalso(error=RuntimeError("el modelo se cayó"))

        assert await resumir(cliente, MENSAJES) is None

    async def test_una_respuesta_vacia_no_borra_el_resumen(self) -> None:
        cliente = ClienteFalso("   ")

        assert await resumir(cliente, MENSAJES) is None

    async def test_sin_mensajes_conserva_el_resumen_previo(self) -> None:
        cliente = ClienteFalso()

        resumen = await resumir(cliente, [], resumen_previo="Lo de antes")

        assert resumen == "Lo de antes"
        assert cliente.llamadas == [], "no se llama al modelo si no hay nada que resumir"

    @pytest.mark.parametrize("error", [TimeoutError("timeout"), ValueError("raro")])
    async def test_cualquier_error_se_registra_y_devuelve_none(self, error: Exception) -> None:
        cliente = ClienteFalso(error=error)

        assert await resumir(cliente, MENSAJES) is None
