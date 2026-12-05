"""Vocabulario del formulario dentro de la búsqueda de campos (T10.7; antes «sinónimos», T9.5/D67).

El mapa de sinónimos que vivía en código (`app/catalog/sinonimos.py`) **se retiró**: desde T10.7 el
vocabulario sale de `contexto_formulario` y `buscar_campo` lo lee de la caché que llena
`contexto_repo` (ver `docs/08_DECISIONES.md`, D83). Se prueban dos cosas distintas a propósito:

* `variantes_del_vocabulario()` es **texto puro**: qué consultas alternativas se generan a partir de
  los términos del formulario, incluida la **sustitución dentro de la frase**.
* `buscar_campo()` es **la política**: en qué orden se prueba esa red (y que nunca adelanta a la
  coincidencia literal) y **qué** se devuelve (sin la cola que roza el umbral, que entra por ruido
  de similitud y no por significado).
"""

from __future__ import annotations

import pytest

from app.catalog import service
from app.catalog.contexto import MAX_VARIANTES, EntradaDeContexto, variantes_del_vocabulario
from app.catalog.service import CoincidenciaCampo
from app.db.detalle_repo import CampoCatalogo

FORM = 1092

#: El vocabulario tal y como queda en `contexto_formulario` (misma semilla que
#: `migrations/sql/03_actualizar_contexto_formulario.sql`): la `clave` es lo que dice el usuario y
#: el `valor`, las palabras que el catálogo **sí** usa, separadas por comas.
VOCABULARIO: tuple[tuple[str, str], ...] = (
    ("monto", "importe, valor, total"),
    ("montos", "importe, valor"),
    ("monto total", "importe, total"),
    ("importe", "monto, valor"),
    ("total", "importe, monto"),
    ("valor", "importe, monto"),
    ("precio", "importe, valor"),
    ("costo", "importe, valor"),
    ("cifra", "importe, numero"),
    ("fecha", "vencimiento, emision"),
    ("plazo", "vencimiento, fecha"),
    ("vence", "vencimiento"),
    ("documento", "comprobante"),
    ("comprobante", "documento"),
    ("contratista", "proveedor, empresa"),
    ("proveedor", "contratista, empresa"),
    ("empresa", "contratista, proveedor"),
    ("razon social", "empresa, proveedor"),
    ("comentario", "observacion, observaciones"),
    ("observacion", "comentario, comentarios"),
    ("descripcion", "detalle"),
)


def _terminos() -> tuple[EntradaDeContexto, ...]:
    """El vocabulario del formulario, como lo devuelve `contexto_repo.terminos`."""
    return tuple(
        EntradaDeContexto(tipo="sinonimo", clave=clave, valor=valor, campo=None, prioridad=200)
        for clave, valor in VOCABULARIO
    )


def _termino(clave: str, valor: str, *, campo: str | None = None) -> EntradaDeContexto:
    return EntradaDeContexto(tipo="sinonimo", clave=clave, valor=valor, campo=campo, prioridad=200)


def _coincidencia(nombre: str, score: float) -> CoincidenciaCampo:
    """Coincidencia de un campo inventado, con la puntuación que interese en la prueba."""
    return CoincidenciaCampo(
        campo=CampoCatalogo(
            nombre_campo=nombre,
            etiqueta=nombre.title(),
            tipo_dato="TEXT",
            posicion="DETALLE",
            grupo="",
        ),
        score=score,
    )


def _difusa_falsa(
    monkeypatch: pytest.MonkeyPatch, respuestas: dict[str, list[CoincidenciaCampo]]
) -> list[str]:
    """Sustituye la búsqueda difusa por un diccionario consulta → resultado."""
    consultas: list[str] = []

    def falso(_username: str, texto: str, **_kwargs: object) -> list[CoincidenciaCampo]:
        consultas.append(texto)
        return respuestas.get(texto, [])

    monkeypatch.setattr(service, "_campos_por_similitud", falso)
    return consultas


def _contexto_falso(
    monkeypatch: pytest.MonkeyPatch, terminos: list[EntradaDeContexto]
) -> list[int]:
    """Deja el vocabulario del formulario en la caché (como lo deja `refrescar`)."""
    consultados: list[int] = []

    def falso(cod_form: int) -> tuple[EntradaDeContexto, ...]:
        consultados.append(cod_form)
        return tuple(terminos)

    monkeypatch.setattr(service.contexto_repo, "terminos", falso)
    return consultados


class TestVariantesDelVocabulario:
    """Generación de consultas alternativas (texto puro, sin base de datos)."""

    def test_una_palabra_de_negocio_da_sus_equivalentes(self) -> None:
        resultado = variantes_del_vocabulario("monto", _terminos())

        assert resultado[0] == "importe"
        assert set(resultado) >= {"importe", "valor", "total"}

    def test_no_devuelve_el_original_ni_repetidos(self) -> None:
        resultado = variantes_del_vocabulario("importe", _terminos())

        assert "importe" not in resultado
        assert len(resultado) == len(set(resultado))

    def test_consulta_larga_propone_las_palabras_sueltas(self) -> None:
        """El caso real de D67: el agente pidió varios campos en una sola búsqueda."""
        variantes = variantes_del_vocabulario(
            "monto importe moneda tipo de comprobante", _terminos()
        )

        assert "importe" in variantes

    def test_sustituye_dentro_de_la_frase(self) -> None:
        # Se sube el tope para ver todas las sustituciones: con el de producción (8) la lista se
        # corta antes de llegar a la segunda palabra de la frase.
        variantes = variantes_del_vocabulario(
            "monto bruto de la contratista", _terminos(), maximo=20
        )

        # La sustitución cambia **la palabra** y conserva el resto de la frase, y va después de las
        # palabras sueltas: una frase larga diluye la puntuación, así que primero se prueba lo que
        # el catálogo reconoce palabra a palabra.
        assert "importe bruto de la contratista" in variantes
        assert variantes.index("importe") < variantes.index("importe bruto de la contratista")

    def test_no_repite_el_equivalente_que_ya_esta_en_la_consulta(self) -> None:
        variantes = variantes_del_vocabulario("monto importe moneda", _terminos())

        assert "importe importe moneda" not in variantes
        assert "importe" in variantes

    def test_texto_sin_vocabulario(self) -> None:
        assert variantes_del_vocabulario("correlativo", _terminos()) == []

    def test_sin_terminos_no_hay_variantes(self) -> None:
        """Un formulario **sin contexto cargado** no tiene vocabulario (consecuencia de D83)."""
        assert variantes_del_vocabulario("monto", ()) == []

    def test_texto_vacio(self) -> None:
        assert variantes_del_vocabulario("   ", _terminos()) == []

    def test_mayusculas_y_tildes_dan_las_mismas_variantes(self) -> None:
        assert variantes_del_vocabulario("MONTO", _terminos()) == variantes_del_vocabulario(
            "monto", _terminos()
        )
        assert variantes_del_vocabulario("MONTO", _terminos())

    def test_numero_acotado_de_variantes(self) -> None:
        muchas = "monto importe total valor precio costo cifra fecha"

        assert len(variantes_del_vocabulario(muchas, _terminos())) <= MAX_VARIANTES


class TestPoliticaDelVocabulario:
    """`buscar_campo`: dónde entra el vocabulario y qué devuelve."""

    def test_si_la_difusa_acierta_no_se_prueba_el_vocabulario(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        consultas = _difusa_falsa(monkeypatch, {"monto": [_coincidencia("MONTOBRUTO", 91.0)]})
        _contexto_falso(monkeypatch, [_termino("monto", "importe, valor, total")])

        resultado = service.buscar_campo("u", "monto", cod_form=FORM)

        assert [c.campo.nombre_campo for c in resultado] == ["MONTOBRUTO"]
        assert consultas == ["monto"]

    def test_una_palabra_de_negocio_resuelve_por_el_contexto(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """«monto» no está en ninguna etiqueta y el vocabulario lo lleva a `importe`."""
        consultas = _difusa_falsa(monkeypatch, {"importe": [_coincidencia("IMPORTE", 94.0)]})
        _contexto_falso(monkeypatch, [_termino("monto", "importe, valor, total")])

        resultado = service.buscar_campo("u", "monto", cod_form=FORM)

        assert [c.campo.nombre_campo for c in resultado] == ["IMPORTE"]
        assert consultas == ["monto", "importe"]

    def test_devuelve_solo_los_comparables_al_mejor(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Medido: junto a `IMPORTE`, `PROVEEDOR` entraba con 80,8 (roza el umbral)."""
        _difusa_falsa(
            monkeypatch,
            {
                "importe": [
                    _coincidencia("IMPORTE", 94.7),
                    _coincidencia("IMPORTENETO", 92.9),
                    _coincidencia("PROVEEDOR", 80.8),
                ]
            },
        )
        _contexto_falso(monkeypatch, [_termino("monto", "importe, valor, total")])

        resultado = service.buscar_campo("u", "monto", cod_form=FORM)

        assert [c.campo.nombre_campo for c in resultado] == ["IMPORTE", "IMPORTENETO"]

    def test_la_sustitucion_en_frase_es_el_ultimo_escalon(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Cuando solo responde la frase completa, la `clave` **no** se da por dicha (T10.7).

        «monto bruto de la contratista» no dice «monto» a secas: la cobertura de lo que dijo el
        usuario dentro de la clave se queda en 23,8 (por debajo de `UMBRAL_CLAVE`), así que el
        contexto por frase no entra y resuelve la sustitución: «importe bruto de la contratista».
        """
        consultas = _difusa_falsa(
            monkeypatch, {"importe bruto de la contratista": [_coincidencia("MONTOBRUTO", 95.0)]}
        )
        _contexto_falso(monkeypatch, [_termino("monto", "importe, valor, total")])

        resultado = service.buscar_campo("u", "monto bruto de la contratista", cod_form=FORM)

        assert [c.campo.nombre_campo for c in resultado] == ["MONTOBRUTO"]
        assert consultas[0] == "monto bruto de la contratista"
        assert consultas[-1] == "importe bruto de la contratista"

    def test_sin_vocabulario_ni_coincidencias_devuelve_vacio(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """«capital de Francia» no tiene vocabulario: se prueba la difusa y se para.

        Desde T9.12, antes de darse por vencida, se prueban las **palabras sueltas** (aquí no
        encuentran nada tampoco), pero la difusa con la consulta completa sigue yendo primero.
        """
        consultas = _difusa_falsa(monkeypatch, {})
        _contexto_falso(monkeypatch, _terminos())

        assert service.buscar_campo("u", "capital de Francia", cod_form=FORM) == []
        assert consultas[0] == "capital de Francia"
        assert set(consultas[1:]) <= {"capital", "francia"}

    def test_texto_vacio_no_dispara_el_vocabulario(self, monkeypatch: pytest.MonkeyPatch) -> None:
        consultas = _difusa_falsa(monkeypatch, {})
        _contexto_falso(monkeypatch, _terminos())

        assert service.buscar_campo("u", "   ", cod_form=FORM) == []
        assert consultas == ["   "]

    def test_sin_contexto_cargado_no_hay_vocabulario(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """La consecuencia de D83, explícita: sin contexto, «monto» **no** encuentra nada.

        Antes de T10.7 esto lo cubría el mapa en código; ahora el vocabulario es del formulario y
        hay que cargárselo (`scripts/sembrar_contexto.py`). Se prueba para que el cambio no pase
        inadvertido si alguien retira la semilla sin darse cuenta.
        """
        consultas = _difusa_falsa(monkeypatch, {"importe": [_coincidencia("IMPORTE", 94.0)]})
        _contexto_falso(monkeypatch, [])

        assert service.buscar_campo("u", "monto", cod_form=FORM) == []
        assert consultas == ["monto"]


class TestBusquedaPorPalabras:
    """T9.12: con **varias** palabras, la palabra literal manda sobre el vocabulario.

    Medido en T9.11 en dos formularios recién probados: «importe facturado importe del
    comprobante» resolvía por sustitución a `MONTODEIGV` (92,2 —«Monto de IGV»—) y a
    `ADJUNTARCONFORMIDADDELSERVICIO` (90,6 —«…/Valorización»—), y ese candidato **bloqueaba** la
    búsqueda de «importe», que existe como etiqueta con puntuación plena. El agente sumó el IGV.
    """

    def test_la_palabra_literal_gana_al_vocabulario(self, monkeypatch: pytest.MonkeyPatch) -> None:
        consultas = _difusa_falsa(
            monkeypatch,
            {
                "importe": [_coincidencia("IMPORTE", 94.7)],
                "valor": [_coincidencia("MONTODEIGV", 92.2)],
            },
        )
        _contexto_falso(monkeypatch, [_termino("monto", "valor")])

        resultado = service.buscar_campo("u", "importe facturado", cod_form=FORM)

        assert [c.campo.nombre_campo for c in resultado] == ["IMPORTE"]
        assert "importe" in consultas
        assert "valor" not in consultas, "el vocabulario no debe llegar a probarse"

    def test_si_ninguna_palabra_existe_entra_el_vocabulario(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        consultas = _difusa_falsa(monkeypatch, {"valor": [_coincidencia("MONTOBRUTO", 95.0)]})
        _contexto_falso(monkeypatch, [_termino("monto", "valor")])

        resultado = service.buscar_campo("u", "monto facturado", cod_form=FORM)

        assert [c.campo.nombre_campo for c in resultado] == ["MONTOBRUTO"]
        assert consultas[0] == "monto facturado"
        assert "valor" in consultas

    def test_devuelve_como_mucho_el_limite(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Varias palabras dan varios candidatos: se acotan al límite que pide la tool."""
        _difusa_falsa(
            monkeypatch,
            {
                "importe": [_coincidencia(f"CAMPO{n}", 95.0 - n) for n in range(4)],
                "comprobante": [_coincidencia("TIPOCOMPROBANTE", 94.0)],
            },
        )
        _contexto_falso(monkeypatch, _terminos())

        resultado = service.buscar_campo("u", "importe comprobante", cod_form=FORM, limite=3)

        assert len(resultado) == 3
