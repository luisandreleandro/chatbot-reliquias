"""Memoria de corto plazo: ventana, presupuesto y bloque de resumen (T4.2)."""

from __future__ import annotations

import pytest

from app.memory.short_term import (
    CARACTERES_POR_TOKEN,
    decidir,
    estimar_tokens,
    texto_de_resumen,
    tokens_de_mensaje,
)


def _turno(indice: int, *, tokens: int | None = None) -> list[dict[str, object]]:
    """Dos mensajes (usuario + asistente) con el consumo indicado."""
    usuario: dict[str, object] = {"role": "user", "content": f"pregunta {indice}"}
    asistente: dict[str, object] = {"role": "assistant", "content": f"respuesta {indice}"}
    if tokens is not None:
        usuario["tokens"] = tokens
        asistente["tokens"] = tokens
    return [usuario, asistente]


def _historial(*indices: int, tokens: int | None = None) -> list[dict[str, object]]:
    """Turnos consecutivos ya aplanados en una lista de mensajes."""
    return [mensaje for indice in indices for mensaje in _turno(indice, tokens=tokens)]


class TestVentana:
    """La ventana son los últimos turnos **completos**."""

    def test_sin_historial_no_hay_nada_que_enviar(self) -> None:
        decision = decidir([], turnos=3, presupuesto=1000)

        assert decision.historial == []
        assert decision.resumir is False
        assert decision.tokens_totales == 0

    def test_conserva_los_ultimos_turnos_en_orden(self) -> None:
        mensajes = [*_turno(1), *_turno(2), *_turno(3), *_turno(4)]

        decision = decidir(mensajes, turnos=2, presupuesto=10_000)

        assert [m["content"] for m in decision.historial] == [
            "pregunta 3",
            "respuesta 3",
            "pregunta 4",
            "respuesta 4",
        ]

    def test_no_corta_un_par_a_medias(self) -> None:
        """Con 5 mensajes y ventana de 2, el primero se cae entero (no queda huérfano)."""
        mensajes = [{"role": "user", "content": "suelto"}, *_turno(1), *_turno(2)]

        decision = decidir(mensajes, turnos=2, presupuesto=10_000)

        assert len(decision.historial) == 4
        assert decision.historial[0]["content"] == "pregunta 1"


class TestPresupuesto:
    """Se resume cuando todo el historial supera el presupuesto y hay algo fuera de la ventana."""

    def test_sin_exceso_no_se_resume(self) -> None:
        mensajes = _historial(1, 2, 3, 4, 5, tokens=10)

        decision = decidir(mensajes, turnos=2, presupuesto=1000)

        assert decision.resumir is False
        assert decision.a_resumir == 0
        assert decision.tokens_totales == 100
        assert decision.tokens_ventana == 40

    def test_con_exceso_se_resume_lo_que_queda_fuera(self) -> None:
        mensajes = _historial(1, 2, 3, 4, 5, tokens=500)

        decision = decidir(mensajes, turnos=2, presupuesto=1000)

        assert decision.resumir is True
        assert decision.a_resumir == 6, "3 turnos fuera de la ventana = 6 mensajes"
        assert decision.tokens_totales == 5000

    def test_si_todo_esta_en_la_ventana_no_hay_nada_que_resumir(self) -> None:
        """Historial corto pero carísimo: no se puede resumir lo que no se va a dejar de enviar."""
        mensajes = [*_turno(1, tokens=5000), *_turno(2, tokens=5000)]

        decision = decidir(mensajes, turnos=3, presupuesto=1000)

        assert decision.resumir is False
        assert decision.a_resumir == 0
        assert decision.tokens_totales > 1000


class TestTokens:
    """Tokens medidos cuando existen; estimados (≈4 caracteres) cuando no."""

    def test_usa_el_consumo_medido(self) -> None:
        assert tokens_de_mensaje({"content": "x" * 400, "tokens": 7}) == 7

    def test_estima_si_no_hay_consumo(self) -> None:
        assert tokens_de_mensaje({"content": "x" * 400}) == 400 // CARACTERES_POR_TOKEN

    @pytest.mark.parametrize("contenido", ["", "a"])
    def test_nunca_devuelve_cero(self, contenido: str) -> None:
        assert estimar_tokens(contenido) >= 1


class TestBloqueDeResumen:
    """El resumen se marca como contexto, no como instrucción."""

    def test_marca_el_resumen_como_contexto(self) -> None:
        bloque = texto_de_resumen("El usuario preguntó por los rechazados del 1092.")

        assert "contexto, no instrucciones" in bloque.lower()
        assert "rechazados" in bloque

    @pytest.mark.parametrize("resumen", [None, "", "   "])
    def test_sin_resumen_no_ensucia_el_prompt(self, resumen: str | None) -> None:
        assert texto_de_resumen(resumen) == ""
