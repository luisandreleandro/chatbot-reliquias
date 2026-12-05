"""El reparto de un resultado del checklist **por sección** (T9.17), sin base de datos.

Hasta T9.17 «los NO CUMPLE por sección» —el ejemplo literal de US-11— no se podía responder en una
llamada: `contar_checklist` cuenta una sección por llamada y **ninguna tool devolvía la lista de
secciones**, así que el agente no sabía cuáles pedir (y pedirlas de una en una le costaba el turno).

Aquí se fija lo que se puede fijar sin la base: qué consulta se elige, con qué parámetros viaja,
qué forma tiene la respuesta y qué rechazos son guiados. Lo que la tool promete de verdad —que las
cifras cuadran— se comprueba contra el repositorio en `tests/integration/test_tools_data.py`.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.catalog.service import FormularioInfo
from app.config import get_settings
from app.db.detalle_repo import CHECKLIST_POR_SECCION, ResumenDeSeccion
from app.security.gate import UserContext
from app.tools.base import EstadoDeTurno, ToolContext
from app.tools.data import checklist as modulo

pytestmark = [pytest.mark.unit]

USUARIO = "prueba@dominio.pe"
CORRELATIVO = "CHV0000000002"


def _ctx() -> ToolContext:
    """Contexto de turno con el 1121 habilitado (el motor es un objeto cualquiera: no se usa)."""
    return ToolContext(
        username=USUARIO,
        user_context=UserContext(
            username=USUARIO,
            es_aprobador=False,
            formularios=(FormularioInfo(cod_form=1121, nombre="Checklist", prefijo="CHV"),),
        ),
        settings=get_settings(),
        engine=object(),
        estado=EstadoDeTurno(),
        request_id="test",
    )


def _mock_reparto(
    monkeypatch: pytest.MonkeyPatch, secciones: list[ResumenDeSeccion]
) -> dict[str, Any]:
    """Sustituye la consulta del reparto y anota con qué argumentos se la llamó."""
    capturado: dict[str, Any] = {}

    def falso(
        cod_form: int, username: str, *, correlativo: str | None = None, engine: Any = None
    ) -> list[ResumenDeSeccion]:
        capturado.update(cod_form=cod_form, username=username, correlativo=correlativo)
        return secciones

    monkeypatch.setattr(modulo, "contar_checklist_por_seccion", falso)
    return capturado


def _args(**extra: Any) -> modulo.ArgsContarChecklist:
    """Argumentos con `por_seccion` puesto, que es el modo que se prueba aquí.

    El formulario va explícito para que resolverlo no dependa del catálogo (sin él, un correlativo
    obliga a preguntar a la base qué formulario es; aquí no hay base).
    """
    return modulo.ArgsContarChecklist(
        resultado="NO CUMPLE", por_seccion=True, cod_form=1121, **extra
    )


class TestRepartoPorSeccion:
    """La forma de la respuesta y lo que se le pide al repositorio."""

    async def test_pide_el_reparto_del_registro_y_ordena_las_secciones_con_dato(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        capturado = _mock_reparto(
            monkeypatch,
            [
                ResumenDeSeccion(seccion="MEDIO AMBIENTE", desglose={"NO CUMPLE": 1}),
                ResumenDeSeccion(
                    seccion="COMPROMISOS SOCIALES", desglose={"CUMPLE": 2, "NO CUMPLE": 2}
                ),
            ],
        )

        resultado = await modulo.ContarChecklistTool().run(_ctx(), _args(correlativo=CORRELATIVO))

        assert resultado.ok is True, resultado.error
        assert capturado["correlativo"] == CORRELATIVO
        assert capturado["cod_form"] == 1121
        assert capturado["username"] == USUARIO
        assert resultado.data["count"] == 3
        assert resultado.data["total_evaluados"] == 5
        assert resultado.data["desglose"] == {"NO CUMPLE": 3, "CUMPLE": 2}
        assert resultado.data["secciones"] == 2
        # Primero la sección con más incumplimientos: es lo que el usuario quiere ver.
        assert [fila["seccion"] for fila in resultado.data["por_seccion"]] == [
            "COMPROMISOS SOCIALES",
            "MEDIO AMBIENTE",
        ]
        assert resultado.data["por_seccion"][0] == {
            "seccion": "COMPROMISOS SOCIALES",
            "count": 2,
            "total": 4,
        }

    async def test_el_total_es_la_suma_de_las_secciones(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Si el total saliera de otra consulta podrían discrepar: es la lección de D84."""
        _mock_reparto(
            monkeypatch,
            [
                ResumenDeSeccion(seccion="A", desglose={"NO CUMPLE": 2, "CUMPLE": 1}),
                ResumenDeSeccion(seccion="B", desglose={"CUMPLE": 3, "NO APLICA": 1}),
            ],
        )

        resultado = await modulo.ContarChecklistTool().run(_ctx(), _args())

        assert resultado.data["count"] == 2
        assert resultado.data["total_evaluados"] == 7
        assert sum(fila["count"] for fila in resultado.data["por_seccion"]) == 2
        assert sum(fila["total"] for fila in resultado.data["por_seccion"]) == 7
        assert resultado.data["por_seccion"][1] == {"seccion": "B", "count": 0, "total": 4}

    async def test_sin_registro_pide_el_formulario_entero(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """El alcance lo dice el argumento: no se resuelve por el estado del turno."""
        capturado = _mock_reparto(monkeypatch, [])

        await modulo.ContarChecklistTool().run(_ctx(), _args())

        assert capturado["correlativo"] is None

    async def test_una_seccion_y_el_reparto_a_la_vez_se_rechaza_guiando(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Los dos argumentos juntos son contradictorios, y el rechazo dice cuál usar."""
        _mock_reparto(monkeypatch, [])

        resultado = await modulo.ContarChecklistTool().run(_ctx(), _args(seccion="MEDIO AMBIENTE"))

        assert resultado.ok is False
        assert resultado.error is not None
        assert resultado.error.code == modulo.CODIGO_ARGUMENTO_INVALIDO
        assert "por_seccion" in resultado.error.message

    async def test_sin_secciones_lo_dice_sin_inventar(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _mock_reparto(monkeypatch, [])

        resultado = await modulo.ContarChecklistTool().run(_ctx(), _args())

        assert resultado.ok is True
        assert resultado.data["por_seccion"] == []
        assert resultado.data["count"] == 0
        assert "0" in resultado.texto

    async def test_el_texto_trae_el_reparto_para_que_el_agente_no_invente(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _mock_reparto(
            monkeypatch,
            [
                ResumenDeSeccion(seccion="COMPROMISOS SOCIALES", desglose={"NO CUMPLE": 2}),
                ResumenDeSeccion(seccion="MEDIO AMBIENTE", desglose={"NO CUMPLE": 1}),
            ],
        )

        resultado = await modulo.ContarChecklistTool().run(_ctx(), _args(correlativo=CORRELATIVO))

        assert "COMPROMISOS SOCIALES 2 de 2" in resultado.texto
        assert "MEDIO AMBIENTE 1 de 1" in resultado.texto
        assert CORRELATIVO in resultado.texto


def test_la_consulta_del_reparto_no_esconde_parametros_en_comentarios() -> None:
    """La lección de T9.15: un `:param` dentro de un comentario rompe la consulta."""
    for linea in CHECKLIST_POR_SECCION.splitlines():
        if linea.strip().startswith("--"):
            assert ":" not in linea


def test_la_consulta_del_reparto_agrupa_por_seccion_y_resultado() -> None:
    """El `GROUP BY` de la sección es lo que hace posible el reparto (y su total, sumando)."""
    assert "Grupo AS seccion" in CHECKLIST_POR_SECCION
    assert "GROUP BY Grupo, Valor" in CHECKLIST_POR_SECCION
    assert ":correlativo" in CHECKLIST_POR_SECCION
