"""Contexto de negocio del formulario dentro de la búsqueda de campos (T10.2, RF-25/D78).

Se prueban dos cosas distintas, como en las pruebas del vocabulario (T10.7, antes T9.5):

* `terminos_aplicables()` es **texto puro**: qué términos del contexto se dan por dichos cuando el
  usuario escribe algo (plurales incluidos).
* `buscar_campo()` es **la política**: el contexto va **después** de la coincidencia literal y de
  la red por palabras, **antes** del vocabulario sustituido (T10.7), con el anclaje a un campo
  concreto como primera forma de resolver. Y se prueba lo que **no** cambia: sin contexto cargado,
  la búsqueda se comporta como antes de la Fase 10.
"""

from __future__ import annotations

import pytest

from app.catalog import service
from app.catalog.contexto import (
    PUNTUACION_ANCLA,
    EntradaDeContexto,
    terminos_aplicables,
)
from app.catalog.service import CoincidenciaCampo, FormularioInfo
from app.db.detalle_repo import CampoCatalogo

FORM = 1092


def _campo(nombre: str, etiqueta: str = "") -> CampoCatalogo:
    return CampoCatalogo(
        nombre_campo=nombre,
        etiqueta=etiqueta or nombre.title(),
        tipo_dato="TEXT",
        posicion="DETALLE",
        grupo="",
    )


def _coincidencia(nombre: str, score: float) -> CoincidenciaCampo:
    return CoincidenciaCampo(campo=_campo(nombre), score=score)


def _termino(
    clave: str, valor: str, *, campo: str | None = None, prioridad: int = 100
) -> EntradaDeContexto:
    return EntradaDeContexto(
        tipo="sinonimo", clave=clave, valor=valor, campo=campo, prioridad=prioridad
    )


class TestTerminosAplicables:
    """Qué términos del contexto se dan por dichos (texto puro, sin base de datos)."""

    def test_la_clave_exacta_aplica(self) -> None:
        termino = _termino("concepto", "descripcion")

        assert terminos_aplicables("concepto", [termino]) == [termino]

    def test_el_plural_aplica(self) -> None:
        """Quien carga el término escribe «aceptado por SUNAT» y el usuario dice «aceptados»."""
        termino = _termino("aceptado por SUNAT", "validez cpe sunat")

        assert terminos_aplicables("aceptados por SUNAT", [termino]) == [termino]

    def test_tildes_y_mayusculas_dan_igual(self) -> None:
        termino = _termino("Detracción", "autodetraccion")

        assert terminos_aplicables("DETRACCION", [termino]) == [termino]

    def test_una_consulta_sin_relacion_no_aplica(self) -> None:
        termino = _termino("importe facturado", "importe")

        assert terminos_aplicables("capital de Francia", [termino]) == []

    def test_texto_vacio_no_aplica(self) -> None:
        assert terminos_aplicables("   ", [_termino("concepto", "descripcion")]) == []

    def test_conserva_el_orden_de_prioridad(self) -> None:
        primero = _termino("concepto", "descripcion", prioridad=1)
        segundo = _termino("concepto", "detalle", prioridad=2)

        assert terminos_aplicables("concepto", [primero, segundo]) == [primero, segundo]


class TestPoliticaDelContexto:
    """`buscar_campo`: dónde entra el contexto y qué devuelve."""

    def _fake_difusa(
        self, monkeypatch: pytest.MonkeyPatch, respuestas: dict[str, list[CoincidenciaCampo]]
    ) -> list[str]:
        consultas: list[str] = []

        def falso(_username: str, texto: str, **_kwargs: object) -> list[CoincidenciaCampo]:
            consultas.append(texto)
            return respuestas.get(texto, [])

        monkeypatch.setattr(service, "_campos_por_similitud", falso)
        return consultas

    def _fake_contexto(
        self, monkeypatch: pytest.MonkeyPatch, terminos: list[EntradaDeContexto]
    ) -> list[int]:
        """Deja el contexto del formulario en la caché (como lo dejaría la administración)."""
        consultados: list[int] = []

        def falso(cod_form: int) -> tuple[EntradaDeContexto, ...]:
            consultados.append(cod_form)
            return tuple(terminos)

        monkeypatch.setattr(service.contexto_repo, "terminos", falso)
        return consultados

    def _fake_campos(self, monkeypatch: pytest.MonkeyPatch, nombres: list[str]) -> None:
        monkeypatch.setattr(
            service, "campos_de_formulario", lambda *_args, **_kwargs: [_campo(n) for n in nombres]
        )

    def test_si_la_difusa_acierta_el_contexto_ni_se_mira(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._fake_difusa(monkeypatch, {"monto": [_coincidencia("MONTOBRUTO", 91.0)]})
        consultados = self._fake_contexto(monkeypatch, [_termino("monto", "importe")])

        resultado = service.buscar_campo("u", "monto", cod_form=FORM)

        assert [c.campo.nombre_campo for c in resultado] == ["MONTOBRUTO"]
        assert consultados == [], "con coincidencia literal no se consulta el contexto"

    def test_el_termino_anclado_devuelve_solo_ese_campo(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """«concepto» en el 1092 es *Descripción*: decisión de negocio, no sugerencia."""
        self._fake_difusa(monkeypatch, {})
        self._fake_contexto(monkeypatch, [_termino("concepto", "descripcion", campo="DESCRIPCIN")])
        self._fake_campos(monkeypatch, ["DESCRIPCIN", "IMPORTE", "MONEDA"])

        resultado = service.buscar_campo("u", "concepto", cod_form=FORM)

        assert [c.campo.nombre_campo for c in resultado] == ["DESCRIPCIN"]
        assert resultado[0].score == PUNTUACION_ANCLA

    def test_el_ancla_acepta_la_etiqueta_y_el_nombre_tecnico(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._fake_difusa(monkeypatch, {})
        self._fake_contexto(monkeypatch, [_termino("importe", "importe", campo="Importe")])
        self._fake_campos(monkeypatch, ["IMPORTE"])

        resultado = service.buscar_campo("u", "importe", cod_form=FORM)

        assert [c.campo.nombre_campo for c in resultado] == ["IMPORTE"]

    def test_un_ancla_que_no_existe_cae_a_las_palabras_del_termino(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Si el campo anclado no está en el catálogo del usuario, se sigue por el `valor`."""
        consultas = self._fake_difusa(
            monkeypatch, {"descripcion": [_coincidencia("DESCRIPCIN", 93.0)]}
        )
        self._fake_contexto(monkeypatch, [_termino("concepto", "descripcion", campo="FANTASMA")])
        self._fake_campos(monkeypatch, ["DESCRIPCIN"])

        resultado = service.buscar_campo("u", "concepto", cod_form=FORM)

        assert [c.campo.nombre_campo for c in resultado] == ["DESCRIPCIN"]
        assert consultas[-1] == "descripcion"

    def test_un_termino_sin_ancla_prueba_sus_palabras(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        consultas = self._fake_difusa(
            monkeypatch, {"descripcion": [_coincidencia("DESCRIPCIN", 93.0)]}
        )
        self._fake_contexto(monkeypatch, [_termino("concepto", "descripcion, detalle")])

        resultado = service.buscar_campo("u", "concepto", cod_form=FORM)

        assert [c.campo.nombre_campo for c in resultado] == ["DESCRIPCIN"]
        assert consultas == ["concepto", "descripcion"]

    def test_el_contexto_manda_sobre_el_vocabulario_del_formulario(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """«monto» resuelve por el contexto **del formulario**, no por el vocabulario genérico."""
        consultas = self._fake_difusa(
            monkeypatch,
            {
                "valor": [_coincidencia("VALORIZADO", 90.0)],
                "importe": [_coincidencia("IMPORTE", 91.0)],
            },
        )
        self._fake_contexto(monkeypatch, [_termino("monto", "valor")])

        resultado = service.buscar_campo("u", "monto", cod_form=FORM)

        assert [c.campo.nombre_campo for c in resultado] == ["VALORIZADO"]
        assert consultas == ["monto", "valor"]
        assert "importe" not in consultas, "el equivalente genérico no debe llegar a probarse"

    def test_sin_formulario_el_contexto_no_se_usa(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """El contexto es **del formulario**: sin `cod_form` no se aplica vocabulario ajeno.

        Antes de T10.7 esta prueba decía lo contrario: con varios formularios habilitados y ninguno
        indicado, el mapa en código todavía proponía «importe». Ahora el vocabulario es del
        formulario, así que sin poder decidir cuál es **no entra nada** (ni contexto ni
        vocabulario) y la búsqueda se queda vacía, que es lo honesto: responder con el vocabulario
        de otro formulario sería peor que no responder.
        """
        consultas = self._fake_difusa(monkeypatch, {"importe": [_coincidencia("IMPORTE", 94.0)]})
        consultados = self._fake_contexto(monkeypatch, [_termino("monto", "importe")])
        monkeypatch.setattr(
            service,
            "formularios_habilitados_cache",
            lambda *_args, **_kwargs: [
                FormularioInfo(cod_form=1, nombre="Uno", prefijo="UNO"),
                FormularioInfo(cod_form=2, nombre="Dos", prefijo="DOS"),
            ],  # varios formularios: no se puede decidir y el contexto no se usa
        )

        resultado = service.buscar_campo("u", "monto")

        assert resultado == []
        assert consultas == ["monto"]
        assert consultados == []

    def test_el_contexto_anclado_gana_a_la_red_por_palabras(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Medido en el `1116`/`1127`: sin ancla, «importe facturado» devuelve 5 campos vecinos.

        El término con ancla es una decisión de negocio sobre una **frase completa**, así que va
        antes que la red por palabras sueltas de T9.12 (que resuelve por vecindad: `IMPORTE` **y**
        `IMPORTENETO`, `PERCEPCINIMPORTE`…). La coincidencia literal del catálogo sigue mandando:
        eso lo fija `test_si_la_difusa_acierta_el_contexto_ni_se_mira`.
        """
        consultas = self._fake_difusa(monkeypatch, {"importe": [_coincidencia("IMPORTE", 94.7)]})
        self._fake_contexto(
            monkeypatch, [_termino("importe facturado", "importe", campo="IMPORTE")]
        )
        self._fake_campos(monkeypatch, ["IMPORTE", "IMPORTENETO"])

        resultado = service.buscar_campo("u", "importe facturado", cod_form=FORM)

        assert [c.campo.nombre_campo for c in resultado] == ["IMPORTE"]
        assert consultas == ["importe facturado"], "no llegó a la red por palabras sueltas"
