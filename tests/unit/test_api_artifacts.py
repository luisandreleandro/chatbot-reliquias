"""`GET /v1/artifacts/{id}` con el almacén sustituido (T4.3b).

Se comprueba el contrato HTTP (contenido, cabeceras, códigos y saneado del nombre de descarga) sin
tocar PostgreSQL; la propiedad y la caducidad se prueban en
`tests/integration/test_artifacts_repo.py`.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.artifacts import nombre_de_descarga
from app.api.deps import DependeDeContexto, get_almacen, get_user_context
from app.catalog.service import FormularioInfo
from app.core.errors import NoEncontrado
from app.db.models import Artefacto
from app.main import app
from app.security.gate import UserContext

USUARIO = "usuario@dominio.pe"
COMPROBANTES = FormularioInfo(cod_form=1092, nombre="Registro de Comprobantes", prefijo="COM1")


class AlmacenFalso:
    """Devuelve el archivo que se le indique, o lanza lo que se le configure."""

    def __init__(self, ruta: Path | None = None, *, error: Exception | None = None) -> None:
        self.ruta = ruta
        self.error = error
        self.pedidos: list[uuid.UUID] = []

    async def abrir(self, artefacto_id: uuid.UUID) -> tuple[Artefacto, Path]:
        self.pedidos.append(artefacto_id)
        if self.error is not None:
            raise self.error
        assert self.ruta is not None
        fila = Artefacto(
            id=artefacto_id,
            username=USUARIO,
            kind="file",
            mime="text/csv",
            titulo="Conteo de registros",
            ruta=self.ruta.name,
        )
        return fila, self.ruta


@pytest.fixture
def archivo(tmp_path: Path) -> Path:
    ruta = tmp_path / "conteo.csv"
    ruta.write_bytes(b"cod_form,total\n1092,36\n")
    return ruta


@pytest.fixture
def cliente() -> Iterator[TestClient]:
    contexto = UserContext(username=USUARIO, es_aprobador=False, formularios=(COMPROBANTES,))
    app.dependency_overrides[get_user_context] = lambda: contexto
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _con_almacen(almacen: AlmacenFalso) -> None:
    """Sustituye el almacén **manteniendo** la dependencia del usuario autenticado.

    Si se devolviera el almacén sin pedir el contexto, estas pruebas dejarían de comprobar que
    `GET /v1/artifacts/{id}` pasa por la autenticación (y por la puerta `cUsaChatbot`).
    """

    def _dependencia(contexto: DependeDeContexto) -> AlmacenFalso:
        return almacen

    app.dependency_overrides[get_almacen] = _dependencia


class TestDescarga:
    """El dueño recibe el archivo."""

    def test_devuelve_el_contenido(self, cliente: TestClient, archivo: Path) -> None:
        _con_almacen(AlmacenFalso(archivo))

        respuesta = cliente.get(f"/v1/artifacts/{uuid.uuid4()}")

        assert respuesta.status_code == 200
        assert respuesta.content == b"cod_form,total\n1092,36\n"
        assert respuesta.headers["content-type"].startswith("text/csv")

    def test_indica_el_nombre_de_descarga(self, cliente: TestClient, archivo: Path) -> None:
        _con_almacen(AlmacenFalso(archivo))

        respuesta = cliente.get(f"/v1/artifacts/{uuid.uuid4()}")

        cabecera = respuesta.headers["content-disposition"]
        assert cabecera.startswith("attachment;")
        assert "Conteo" in cabecera and "registros" in cabecera

    def test_no_deja_que_el_navegador_adivine_el_tipo(
        self, cliente: TestClient, archivo: Path
    ) -> None:
        _con_almacen(AlmacenFalso(archivo))

        respuesta = cliente.get(f"/v1/artifacts/{uuid.uuid4()}")

        assert respuesta.headers["x-content-type-options"] == "nosniff"


class TestSinAcceso:
    """Lo que no es del usuario se comporta como lo que no existe."""

    def test_otro_usuario_o_inexistente_da_404(self, cliente: TestClient) -> None:
        _con_almacen(AlmacenFalso(error=NoEncontrado()))

        respuesta = cliente.get(f"/v1/artifacts/{uuid.uuid4()}")

        assert respuesta.status_code == 404
        assert respuesta.json()["error"]["code"] == "NO_ENCONTRADO"

    def test_un_identificador_mal_formado_es_rechazado(self, cliente: TestClient) -> None:
        almacen = AlmacenFalso(error=NoEncontrado())
        _con_almacen(almacen)

        respuesta = cliente.get("/v1/artifacts/no-es-un-uuid")

        assert respuesta.status_code == 422
        assert almacen.pedidos == []  # ni siquiera llega al almacén

    def test_sin_token_no_se_descarga(self, cliente: TestClient, archivo: Path) -> None:
        almacen = AlmacenFalso(archivo)
        _con_almacen(almacen)
        app.dependency_overrides.pop(get_user_context, None)

        respuesta = cliente.get(f"/v1/artifacts/{uuid.uuid4()}")

        assert respuesta.status_code == 401
        assert almacen.pedidos == []


class TestNombreDeDescarga:
    """El nombre lo escribe el servidor: nada de comillas ni saltos de línea."""

    @pytest.mark.parametrize(
        ("titulo", "esperado"),
        [
            ("Conteo de registros", "Conteo de registros"),
            ('informe"; filename="otro.csv', "informe filenameotro.csv"),
            ("linea\nnueva.csv", "lineanueva.csv"),
            ("../../secreto.csv", "secreto.csv"),
            ("....", "respaldo.csv"),
            ("", "respaldo.csv"),
        ],
    )
    def test_sanea_el_titulo(self, titulo: str, esperado: str) -> None:
        assert nombre_de_descarga(titulo, "respaldo.csv") == esperado

    def test_recorta_titulos_larguisimos(self) -> None:
        assert len(nombre_de_descarga("t" * 500, "x.csv")) <= 100
