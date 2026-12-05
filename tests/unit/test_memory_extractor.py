"""Extractor de memoria: esquema estricto, tolerancia y recortes (T4.2c)."""

from __future__ import annotations

from typing import Any

import pytest

from app.llm.client import RespuestaLLM
from app.memory import extractor

MENSAJES = [
    {"role": "user", "content": "Recuerda que siempre trabajo con el formulario 1092"},
    {"role": "assistant", "content": "Lo tendré en cuenta."},
]


class ClienteFalso:
    """Cliente del LLM de mentira."""

    def __init__(
        self, contenido: str = '{"hechos": []}', *, error: Exception | None = None
    ) -> None:
        self.contenido = contenido
        self.error = error
        self.llamadas: list[list[dict[str, Any]]] = []

    async def completar(self, mensajes: list[dict[str, Any]], **_: Any) -> RespuestaLLM:
        self.llamadas.append(mensajes)
        if self.error is not None:
            raise self.error
        return RespuestaLLM(contenido=self.contenido, finish_reason="stop")


class TestParseo:
    """El modelo devuelve JSON… casi siempre."""

    def test_lee_el_json_esperado(self) -> None:
        propuestas = extractor.parsear(
            '{"hechos": [{"tipo": "preferencia", "texto": "Trabaja con el 1092",'
            ' "importancia": 2}]}'
        )

        assert len(propuestas) == 1
        assert propuestas[0].tipo == "preferencia"
        assert propuestas[0].importancia == 2

    def test_acepta_json_envuelto_en_prosa(self) -> None:
        """Los modelos añaden texto aunque se les pida solo el JSON."""
        propuestas = extractor.parsear(
            'Claro, aquí está:\n{"hechos": [{"tipo": "hecho", "texto": "Es auditor"}]}\n'
            "Espero servirte."
        )

        assert [p.texto for p in propuestas] == ["Es auditor"]

    def test_importancia_por_defecto_es_uno(self) -> None:
        propuestas = extractor.parsear('{"hechos": [{"tipo": "hecho", "texto": "Algo"}]}')

        assert propuestas[0].importancia == 1

    @pytest.mark.parametrize(
        "contenido",
        ["", "   ", "no hay json aquí", '{"hechos": "esto no es una lista"}', "{roto"],
    )
    def test_respuestas_ilegibles_no_rompen(self, contenido: str) -> None:
        assert extractor.parsear(contenido) == []

    def test_descarta_tipos_desconocidos(self) -> None:
        propuestas = extractor.parsear(
            '{"hechos": [{"tipo": "cotilleo", "texto": "Algo"}, '
            '{"tipo": "hecho", "texto": "Válido"}]}'
        )

        assert [p.texto for p in propuestas] == ["Válido"]

    def test_descarta_textos_vacios(self) -> None:
        propuestas = extractor.parsear('{"hechos": [{"tipo": "hecho", "texto": "   "}]}')

        assert propuestas == []

    def test_recorta_textos_larguisimos(self) -> None:
        largo = "x" * (extractor.MAX_CARACTERES * 2)

        propuestas = extractor.parsear(f'{{"hechos": [{{"tipo": "hecho", "texto": "{largo}"}}]}}')

        assert len(propuestas[0].texto) == extractor.MAX_CARACTERES

    def test_limita_el_numero_de_propuestas(self) -> None:
        hechos = ", ".join(
            f'{{"tipo": "hecho", "texto": "hecho {i}"}}'
            for i in range(extractor.MAX_PROPUESTAS + 3)
        )

        propuestas = extractor.parsear(f'{{"hechos": [{hechos}]}}')

        assert len(propuestas) == extractor.MAX_PROPUESTAS

    def test_una_importancia_fuera_de_rango_invalida_la_propuesta(self) -> None:
        contenido = '{"hechos": [{"tipo": "hecho", "texto": "x", "importancia": 9}]}'

        assert extractor.parsear(contenido) == []


class TestExtraccion:
    """Qué se le pide al modelo y cómo se toleran los fallos."""

    async def test_la_instruccion_prohibe_valores_de_registros(self) -> None:
        """D14: la memoria no puede guardar datos de los formularios."""
        cliente = ClienteFalso()

        await extractor.extraer(cliente, MENSAJES)

        peticion = cliente.llamadas[0][0]["content"]
        assert "Qué NO guardar" in peticion
        assert "cifras, importes, correlativos, comentarios" in peticion

    async def test_la_transcripcion_no_lleva_las_observaciones_de_tools(self) -> None:
        cliente = ClienteFalso()
        mensajes = [
            *MENSAJES,
            {"role": "tool", "content": '{"ok": true, "data": {"total": 36}}'},
        ]

        await extractor.extraer(cliente, mensajes)

        assert "total" not in cliente.llamadas[0][0]["content"]

    async def test_incluye_lo_ya_guardado_para_no_repetirlo(self) -> None:
        cliente = ClienteFalso()

        await extractor.extraer(cliente, MENSAJES, memoria_existente=["Trabaja con el 1092"])

        peticion = cliente.llamadas[0][0]["content"]
        assert "YA ESTÁ GUARDADO" in peticion
        assert "Trabaja con el 1092" in peticion

    async def test_sin_conversacion_no_llama_al_modelo(self) -> None:
        cliente = ClienteFalso()

        assert await extractor.extraer(cliente, []) == []
        assert cliente.llamadas == []

    async def test_un_fallo_del_modelo_devuelve_lista_vacia(self) -> None:
        cliente = ClienteFalso(error=RuntimeError("se cayó"))

        assert await extractor.extraer(cliente, MENSAJES) == []
