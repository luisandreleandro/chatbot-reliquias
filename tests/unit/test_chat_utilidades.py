"""Piezas del chat que se prueban sin servicios (T4.4).

Aquí vive lo que no necesita ni base de datos ni modelo: la validación del cuerpo de la petición,
el troceado de la respuesta para SSE y la marca de traza. El flujo completo está en
`tests/integration/test_api_chat.py`.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi import Request
from pydantic import ValidationError

from app.api.chat import _trozos, marcar_request_id
from app.api.schemas import MAX_CARACTERES_MENSAJE, PeticionDeChat, PeticionDeFeedback
from app.core.logging import limpiar_contexto


def _peticion(cabeceras: dict[str, str] | None = None) -> Request:
    """`Request` mínima con las cabeceras indicadas (sin ASGI de por medio)."""
    crudas = [
        (clave.lower().encode(), valor.encode()) for clave, valor in (cabeceras or {}).items()
    ]
    return Request({"type": "http", "headers": crudas, "method": "POST", "path": "/v1/chat"})


class TestPeticionDeChat:
    """El cuerpo de la petición se valida antes de gastar un turno."""

    def test_minima_valida(self) -> None:
        peticion = PeticionDeChat(cod_form=1092, message="¿cuántos hay?")

        assert peticion.conversation_id is None
        assert peticion.stream is False

    def test_cod_form_es_obligatorio(self) -> None:
        """Sin formulario no hay alcance: el bot responde solo de uno concreto (RF-19)."""
        with pytest.raises(ValidationError):
            PeticionDeChat(message="hola")  # type: ignore[call-arg]

    def test_mensaje_vacio_no_vale(self) -> None:
        with pytest.raises(ValidationError):
            PeticionDeChat(cod_form=1092, message="")

    def test_mensaje_demasiado_largo_no_vale(self) -> None:
        with pytest.raises(ValidationError):
            PeticionDeChat(cod_form=1092, message="x" * (MAX_CARACTERES_MENSAJE + 1))

    def test_el_limite_exacto_si_vale(self) -> None:
        peticion = PeticionDeChat(cod_form=1092, message="x" * MAX_CARACTERES_MENSAJE)

        assert len(peticion.message) == MAX_CARACTERES_MENSAJE

    def test_no_se_aceptan_campos_desconocidos(self) -> None:
        """Ni `username`, ni `formularios`, ni nada que pretenda ampliar el alcance."""
        with pytest.raises(ValidationError):
            PeticionDeChat(cod_form=1092, message="hola", username="otro@dominio.pe")  # type: ignore[call-arg]

    def test_conversacion_id_debe_ser_uuid(self) -> None:
        with pytest.raises(ValidationError):
            PeticionDeChat(cod_form=1092, message="hola", conversation_id="123")


class TestPeticionDeFeedback:
    """US-11: valorar una respuesta."""

    def test_valida(self) -> None:
        peticion = PeticionDeFeedback(
            conversation_id=uuid.uuid4(), message_id=uuid.uuid4(), rating=1
        )

        assert peticion.comment is None

    @pytest.mark.parametrize("rating", [-2, 2, 5])
    def test_rating_fuera_de_rango_no_vale(self, rating: int) -> None:
        with pytest.raises(ValidationError):
            PeticionDeFeedback(conversation_id=uuid.uuid4(), message_id=uuid.uuid4(), rating=rating)

    def test_el_mensaje_es_obligatorio(self) -> None:
        """Sin mensaje no se sabe qué se está valorando."""
        with pytest.raises(ValidationError):
            PeticionDeFeedback(conversation_id=uuid.uuid4(), rating=1)  # type: ignore[call-arg]


class TestTrozos:
    """El troceado de SSE no puede perder ni alterar el texto."""

    def test_reconstruye_el_texto(self) -> None:
        texto = "Son 36 registros del formulario 1092 en el estado RECHAZADO, según los datos."

        assert "".join(_trozos(texto)).strip() == texto

    def test_texto_vacio_no_produce_trozos(self) -> None:
        assert _trozos("") == []

    def test_texto_corto_es_un_solo_trozo(self) -> None:
        assert _trozos("Son 36.") == ["Son 36."]

    def test_corta_por_palabra(self) -> None:
        trozos = _trozos(" ".join(["palabra"] * 40))

        assert all(not trozo.startswith(" ") for trozo in trozos)
        assert all("palabrapalabra" not in trozo for trozo in trozos)

    def test_una_palabra_larguisima_no_se_pierde(self) -> None:
        larga = "x" * 500

        assert "".join(_trozos(larga)) == larga


class TestTrazaDeLaPeticion:
    """El identificador del turno se puede reconstruir después (log + auditoría + respuesta)."""

    @pytest.fixture(autouse=True)
    def _contexto_limpio(self) -> Any:
        """Cada prueba arranca sin traza heredada (en producción la limpia el middleware)."""
        limpiar_contexto()
        yield
        limpiar_contexto()

    def test_respeta_el_de_la_cabecera(self) -> None:
        assert marcar_request_id(_peticion({"X-Request-ID": "abc-123"})) == "abc-123"

    def test_genera_uno_si_no_viene(self) -> None:
        identificador = marcar_request_id(_peticion())

        assert identificador
        assert len(identificador) >= 16

    def test_recorta_lo_absurdo(self) -> None:
        """El valor lo manda el cliente y acaba en logs y cabeceras: no puede ser infinito."""
        identificador = marcar_request_id(_peticion({"X-Request-ID": "z" * 500}))

        assert 0 < len(identificador) <= 64

    def test_descarta_los_caracteres_peligrosos(self) -> None:
        """Un identificador con saltos de línea podría inyectar cabeceras."""
        identificador = marcar_request_id(_peticion({"X-Request-ID": "abc\r\nInjected: 1"}))

        assert "\n" not in identificador and "\r" not in identificador
