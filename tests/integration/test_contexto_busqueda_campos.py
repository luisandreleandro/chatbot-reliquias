"""El contexto de negocio del formulario resuelve lo que el catálogo no tiene (T10.2, RF-25/D78).

Estas pruebas hablan contra **SQL Server real** y contra formularios reales, porque lo que se mide
es una situación concreta y verificada en uso:

* en el `1092`, «concepto» **no resuelve a nada** (`buscar_campo` devuelve vacío): no hay ningún
  campo ni vocabulario del formulario que lo cubra, y el usuario que lo probó se quedó sin
  respuesta;
* en el `1116` y el `1127`, «importe facturado» resuelve —desde T9.12— a `IMPORTE`, pero **con
  cinco candidatos alrededor** (`IMPORTENETO`, `PERCEPCINIMPORTE`,
  `DOCUMENTOEMITIDODESDEFACTURADO`…), que es donde el agente se equivoca (D76: sumó el IGV).

Con el contexto cargado: el primer caso pasa a resolverse por **anclaje** (solo el campo que el
administrador decidió) y el segundo deja de ser ambiguo. Y lo que **no** cambia también se prueba:
un formulario sin contexto, o una consulta que el catálogo ya resuelve literalmente, se comportan
exactamente como antes de la Fase 10.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from sqlalchemy import Engine

from app.catalog import service
from app.catalog.contexto import PUNTUACION_ANCLA, EntradaDeContexto
from app.db import contexto_repo

pytestmark = pytest.mark.integration

USUARIO_1092 = "mleandro@hypergis.pe"
USUARIO_1116 = "mochoa@agmr.ca"
USUARIO_1127 = "vzuniga@hypersystemsac.com"

COD_1092 = 1092
COD_1116 = 1116
COD_1127 = 1127


@pytest.fixture(autouse=True)
def _caches_limpias() -> Iterator[None]:
    """Las dos cachés son del proceso: sin esto, un contexto cargado se filtra a otras pruebas."""
    service.limpiar_cache()
    contexto_repo.invalidar()
    yield
    service.limpiar_cache()
    contexto_repo.invalidar()


def _cargar(cod_form: int, *entradas: EntradaDeContexto) -> None:
    """Deja el contexto del formulario en la caché, como lo dejaría la administración."""
    contexto_repo.guardar_en_cache(cod_form, entradas)


def _termino(
    clave: str, valor: str, *, campo: str | None = None, prioridad: int = 100
) -> EntradaDeContexto:
    return EntradaDeContexto(
        tipo="sinonimo", clave=clave, valor=valor, campo=campo, prioridad=prioridad
    )


def _nombres(resultado: list[service.CoincidenciaCampo]) -> list[str]:
    return [coincidencia.campo.nombre_campo for coincidencia in resultado]


class TestElCasoQueNacioElContexto:
    """«Concepto» en el `1092`: el término que el usuario pidió y el catálogo no tiene."""

    def test_sin_contexto_no_resuelve(self, sqlserver: Engine) -> None:
        """Punto de partida medido: hoy esta consulta se queda vacía."""
        assert (
            service.buscar_campo(USUARIO_1092, "concepto", cod_form=COD_1092, engine=sqlserver)
            == []
        )

    def test_con_el_contexto_anclado_resuelve_descripcion(self, sqlserver: Engine) -> None:
        _cargar(COD_1092, _termino("concepto", "descripcion", campo="DESCRIPCIN"))

        resultado = service.buscar_campo(
            USUARIO_1092, "concepto", cod_form=COD_1092, engine=sqlserver
        )

        assert _nombres(resultado) == ["DESCRIPCIN"]
        assert resultado[0].score == PUNTUACION_ANCLA

    def test_con_el_contexto_sin_ancla_resuelve_por_palabras(self, sqlserver: Engine) -> None:
        """Sin `campo`: el `valor` es lo que se prueba, con la mecánica del vocabulario."""
        _cargar(COD_1092, _termino("concepto", "descripcion"))

        resultado = service.buscar_campo(
            USUARIO_1092, "concepto", cod_form=COD_1092, engine=sqlserver
        )

        assert "DESCRIPCIN" in _nombres(resultado)


class TestImporteFacturadoDejaDeSerAmbiguo:
    """El `1116` y el `1127`: el anclaje convierte cinco candidatos en uno."""

    @pytest.mark.parametrize(
        ("usuario", "cod_form"),
        [(USUARIO_1116, COD_1116), (USUARIO_1127, COD_1127)],
    )
    def test_el_anclaje_devuelve_solo_el_campo_decidido(
        self, sqlserver: Engine, usuario: str, cod_form: int
    ) -> None:
        sin_contexto = service.buscar_campo(
            usuario, "importe facturado", cod_form=cod_form, engine=sqlserver
        )
        assert sin_contexto[0].campo.nombre_campo == "IMPORTE"
        assert len(sin_contexto) > 1, "sin contexto llegan los campos vecinos"

        _cargar(cod_form, _termino("importe facturado", "importe", campo="IMPORTE"))

        con_contexto = service.buscar_campo(
            usuario, "importe facturado", cod_form=cod_form, engine=sqlserver
        )

        assert _nombres(con_contexto) == ["IMPORTE"]


class TestLoQueNoCambia:
    """RF-25: sin contexto —o con contexto que no aplica— el comportamiento es el de antes."""

    def test_una_consulta_que_el_catalogo_resuelve_no_pasa_por_el_contexto(
        self, sqlserver: Engine
    ) -> None:
        """El contexto no puede adelantar a una coincidencia literal, ni con un ancla tramposa."""
        antes = service.buscar_campo(USUARIO_1092, "moneda", cod_form=COD_1092, engine=sqlserver)
        _cargar(COD_1092, _termino("moneda", "moneda", campo="INDICACIONES"))

        despues = service.buscar_campo(USUARIO_1092, "moneda", cod_form=COD_1092, engine=sqlserver)

        assert _nombres(despues) == _nombres(antes)
        assert "INDICACIONES" not in _nombres(despues)

    def test_el_contexto_de_un_formulario_no_se_aplica_a_otro(self, sqlserver: Engine) -> None:
        antes = service.buscar_campo(USUARIO_1092, "monto", cod_form=COD_1092, engine=sqlserver)
        # El término vive en el 1116 (otro formulario del proyecto): aquí no debe usarse.
        _cargar(COD_1116, _termino("monto", "monto", campo="IMPORTE"))

        despues = service.buscar_campo(USUARIO_1092, "monto", cod_form=COD_1092, engine=sqlserver)

        assert _nombres(despues) == _nombres(antes)

    def test_una_consulta_sin_relacion_sigue_vacia(self, sqlserver: Engine) -> None:
        _cargar(COD_1092, _termino("concepto", "descripcion", campo="DESCRIPCIN"))

        assert (
            service.buscar_campo(
                USUARIO_1092, "capital de Francia", cod_form=COD_1092, engine=sqlserver
            )
            == []
        )

    def test_un_ancla_a_un_campo_inexistente_no_inventa_nada(self, sqlserver: Engine) -> None:
        _cargar(COD_1092, _termino("concepto", "descripcion", campo="NOEXISTE"))

        resultado = service.buscar_campo(
            USUARIO_1092, "concepto", cod_form=COD_1092, engine=sqlserver
        )

        assert "NOEXISTE" not in _nombres(resultado)
        assert "DESCRIPCIN" in _nombres(resultado)
