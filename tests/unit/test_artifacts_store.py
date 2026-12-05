"""Almacén de artefactos: rutas, extensiones y escritura (T4.3b).

Lo importante aquí es que el nombre del archivo lo genera el módulo y que **nada** que venga de
fuera (ni del modelo, ni de una fila de la base manipulada) puede hacer que se lea o escriba fuera
de `ARTIFACTS_DIR`.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from app.artifacts import store
from app.config import Settings
from app.core.errors import ErrorDependencia, NoEncontrado


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(  # type: ignore[arg-type]
        _env_file=None,  # type: ignore[call-arg]
        JWT_KEY="clave-de-prueba",
        ARTIFACTS_DIR=tmp_path,
        ARTIFACT_TTL_HOURS=24,
    )


class SesionFalsa:
    """Sesión de PostgreSQL de mentira: solo lo que usa el almacén al guardar."""

    def __init__(self) -> None:
        self.filas: list[object] = []

    def add(self, fila: object) -> None:
        self.filas.append(fila)

    async def flush(self) -> None:
        return None


def _almacen(
    settings: Settings, *, username: str = "usuario@dominio.pe"
) -> store.AlmacenDeArtefactos:
    return store.AlmacenDeArtefactos(SesionFalsa(), settings, username=username)  # type: ignore[arg-type]


class TestExtensiones:
    """El sufijo sale del tipo MIME, no de un nombre que venga de fuera."""

    @pytest.mark.parametrize(
        ("mime", "esperada"),
        [
            ("image/png", ".png"),
            ("application/pdf", ".pdf"),
            ("text/csv", ".csv"),
            ("text/csv; charset=utf-8", ".csv"),
            ("application/octet-stream", ".bin"),
        ],
    )
    def test_extension_por_mime(self, mime: str, esperada: str) -> None:
        assert store.extension_de(mime) == esperada

    def test_url_de_descarga(self) -> None:
        identificador = uuid.uuid4()

        assert store.url_de(identificador) == f"/v1/artifacts/{identificador}"


class TestRutas:
    """Nada se sale del directorio de artefactos."""

    def test_el_nombre_se_resuelve_dentro_del_directorio(self, settings: Settings) -> None:
        ruta = _almacen(settings)._ruta("abc123.png")

        assert ruta.parent == Path(settings.artifacts_dir).resolve()
        assert ruta.name == "abc123.png"

    @pytest.mark.parametrize(
        "nombre",
        [
            "../../etc/passwd",
            "sub/dir/archivo.png",
            "/etc/passwd",
            "..\\..\\windows\\system32\\cmd.exe",
        ],
    )
    def test_una_ruta_manipulada_no_escapa(self, settings: Settings, nombre: str) -> None:
        """`ruta` viene de la base: una fila manipulada no puede leer el disco."""
        ruta = _almacen(settings)._ruta(nombre)

        assert ruta.parent == Path(settings.artifacts_dir).resolve()

    def test_la_ruta_no_existe_hasta_que_se_guarda(self, settings: Settings) -> None:
        assert not _almacen(settings)._ruta("nada.png").exists()


class TestGuardar:
    """Escribir el archivo y registrar de quién es."""

    async def test_escribe_el_archivo_y_la_fila(self, settings: Settings) -> None:
        memoria = SesionFalsa()
        almacen = store.AlmacenDeArtefactos(
            memoria,
            settings,
            username="usuario@dominio.pe",  # type: ignore[arg-type]
        )

        artefacto = await almacen.guardar(
            b"contenido", kind="file", mime="text/csv", titulo="Registros"
        )

        assert artefacto.id is not None
        assert artefacto.url == f"/v1/artifacts/{artefacto.id}"
        assert artefacto.meta["bytes"] == len(b"contenido")
        assert len(memoria.filas) == 1
        fila = memoria.filas[0]
        assert fila.username == "usuario@dominio.pe"
        assert fila.ruta.endswith(".csv")
        assert fila.bytes == len(b"contenido")
        assert fila.expira_en is not None

    async def test_el_archivo_queda_en_disco_con_el_nombre_de_la_fila(
        self, settings: Settings
    ) -> None:
        memoria = SesionFalsa()
        almacen = store.AlmacenDeArtefactos(memoria, settings, username="u@d.pe")  # type: ignore[arg-type]

        await almacen.guardar(b"\x89PNG", kind="chart", mime="image/png", titulo="Gráfico")

        fila = memoria.filas[0]
        assert (Path(settings.artifacts_dir) / fila.ruta).read_bytes() == b"\x89PNG"

    async def test_el_titulo_largo_se_recorta(self, settings: Settings) -> None:
        memoria = SesionFalsa()
        almacen = store.AlmacenDeArtefactos(memoria, settings, username="u@d.pe")  # type: ignore[arg-type]

        await almacen.guardar(b"x", kind="file", mime="text/plain", titulo="t" * 500)

        assert len(memoria.filas[0].titulo) <= 200

    async def test_sin_ttl_no_caduca(self, settings: Settings) -> None:
        memoria = SesionFalsa()
        almacen = store.AlmacenDeArtefactos(memoria, settings, username="u@d.pe")  # type: ignore[arg-type]

        await almacen.guardar(b"x", kind="file", mime="text/plain", ttl_horas=0)

        assert memoria.filas[0].expira_en is None

    async def test_un_fallo_de_disco_es_un_error_controlado(self, settings: Settings) -> None:
        """El usuario recibe un 502, no una traza; y no queda una fila apuntando a la nada."""
        roto = Settings(
            _env_file=None,  # type: ignore[call-arg]
            JWT_KEY="clave",
            ARTIFACTS_DIR=Path(settings.artifacts_dir) / "archivo.txt" / "imposible",
        )
        memoria = SesionFalsa()
        almacen = store.AlmacenDeArtefactos(memoria, roto, username="u@d.pe")  # type: ignore[arg-type]
        (Path(settings.artifacts_dir) / "archivo.txt").write_text("no soy un directorio")

        with pytest.raises(ErrorDependencia):
            await almacen.guardar(b"x", kind="file", mime="text/plain")

        assert memoria.filas == []


class TestAbrir:
    """La descarga comprueba el identificador antes de tocar el disco."""

    async def test_un_identificador_mal_formado_no_consulta(self, settings: Settings) -> None:
        with pytest.raises(NoEncontrado):
            await _almacen(settings).abrir("no-es-un-uuid")
