"""Pruebas unitarias de la puerta de acceso (`app.security.gate`, T2.1)."""

from __future__ import annotations

import pytest

from app.catalog.service import FormularioInfo
from app.core.errors import FormularioNoHabilitado, SinAccesoAlBot, SinRolAdministrador
from app.security import gate
from app.security.gate import UserContext

COMPROBANTES = FormularioInfo(cod_form=1092, nombre="Registro de Comprobantes", prefijo="COM1")
CHECKLIST = FormularioInfo(cod_form=1121, nombre="Checklist de Cumplimiento", prefijo="CHV")


def _contexto(*formularios: FormularioInfo) -> UserContext:
    return UserContext(username="usuario@dominio.pe", es_aprobador=False, formularios=formularios)


class TestUserContext:
    """Alcance del usuario."""

    def test_codigos_habilitados(self) -> None:
        contexto = _contexto(COMPROBANTES, CHECKLIST)

        assert contexto.codigos_de_formulario == frozenset({1092, 1121})

    def test_puede_consultar_solo_lo_habilitado(self) -> None:
        contexto = _contexto(COMPROBANTES)

        assert contexto.puede_consultar(1092) is True
        assert contexto.puede_consultar(1121) is False

    def test_exigir_acceso_devuelve_el_formulario(self) -> None:
        contexto = _contexto(COMPROBANTES)

        assert contexto.exigir_acceso(1092).nombre == "Registro de Comprobantes"

    def test_exigir_acceso_falla_con_403(self) -> None:
        contexto = _contexto(COMPROBANTES)

        with pytest.raises(FormularioNoHabilitado) as excinfo:
            contexto.exigir_acceso(1121)

        assert excinfo.value.status_code == 403
        assert excinfo.value.code == "FORMULARIO_NO_HABILITADO"

    def test_el_contexto_es_inmutable(self) -> None:
        contexto = _contexto(COMPROBANTES)

        with pytest.raises(AttributeError):
            contexto.username = "otro@dominio.pe"  # type: ignore[misc]

    def test_formulario_desconocido(self) -> None:
        assert _contexto(COMPROBANTES).formulario(9999) is None


class TestRolDeAdministrador:
    """`exigir_admin`: el rol sale del claim `isAdmin` del JWT (RF-26/D82)."""

    def test_sin_rol_lanza_403(self) -> None:
        with pytest.raises(SinRolAdministrador) as excinfo:
            _contexto(COMPROBANTES).exigir_admin()

        assert excinfo.value.status_code == 403
        assert excinfo.value.code == "SIN_ROL_ADMINISTRADOR"

    def test_con_rol_no_lanza(self) -> None:
        contexto = UserContext(
            username="admin@dominio.pe",
            es_aprobador=False,
            formularios=(COMPROBANTES,),
            es_admin=True,
        )

        contexto.exigir_admin()


class TestLoadUserContext:
    """Construcción del contexto a partir de la base de datos (con el catálogo simulado)."""

    def test_carga_los_formularios_habilitados(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            gate, "_formularios_habilitados", lambda username, **kwargs: [COMPROBANTES, CHECKLIST]
        )

        contexto = gate.load_user_context("usuario@dominio.pe", es_aprobador=True)

        assert contexto.username == "usuario@dominio.pe"
        assert contexto.es_aprobador is True
        assert contexto.codigos_de_formulario == frozenset({1092, 1121})

    def test_ordena_los_formularios_por_nombre(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            gate, "_formularios_habilitados", lambda username, **kwargs: [COMPROBANTES, CHECKLIST]
        )

        contexto = gate.load_user_context("usuario@dominio.pe")

        assert [f.nombre for f in contexto.formularios] == [
            "Checklist de Cumplimiento",
            "Registro de Comprobantes",
        ]

    def test_sin_formularios_habilitados_da_403(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(gate, "_formularios_habilitados", lambda username, **kwargs: [])

        with pytest.raises(SinAccesoAlBot) as excinfo:
            gate.load_user_context("sin.flag@dominio.pe")

        assert excinfo.value.status_code == 403

    @pytest.mark.parametrize("username", ["", "   "])
    def test_usuario_vacio_da_403(self, monkeypatch: pytest.MonkeyPatch, username: str) -> None:
        monkeypatch.setattr(
            gate, "_formularios_habilitados", lambda nombre, **kwargs: [COMPROBANTES]
        )

        with pytest.raises(SinAccesoAlBot):
            gate.load_user_context(username)

    def test_el_mensaje_no_revela_si_el_usuario_existe(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(gate, "_formularios_habilitados", lambda username, **kwargs: [])

        with pytest.raises(SinAccesoAlBot) as excinfo:
            gate.load_user_context("no.existe@dominio.pe")

        assert "no.existe@dominio.pe" not in str(excinfo.value)
