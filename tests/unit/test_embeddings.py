"""Cliente de embeddings: contrato, dimensiones y tolerancia a fallos (T4.2b)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.config import Settings
from app.core.errors import ErrorDependencia
from app.llm.embeddings import ClienteDeEmbeddings


def _settings(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "JWT_KEY": "clave-de-prueba",
        "OPENAI_API_KEY": "clave-falsa",
        "EMBEDDINGS_MODEL_NAME": "text-embedding-3-small",
        "EMBEDDINGS_VECTOR_SIZE": 4,
    }
    base.update(overrides)
    return Settings(_env_file=None, **base)  # type: ignore[arg-type]


class EmbeddingsFalsos:
    """Doble del SDK: devuelve vectores del tamaño pedido o falla."""

    def __init__(self, *, dimension: int = 4, error: Exception | None = None) -> None:
        self.dimension = dimension
        self.error = error
        self.llamadas: list[dict[str, Any]] = []
        self.embeddings = SimpleNamespace(create=self._crear)

    async def _crear(self, **kwargs: Any) -> Any:
        self.llamadas.append(kwargs)
        if self.error is not None:
            raise self.error
        cantidad = len(kwargs["input"])
        return SimpleNamespace(
            data=[SimpleNamespace(embedding=[0.1] * self.dimension) for _ in range(cantidad)]
        )


class TestContrato:
    """Qué se envía al servicio y qué se devuelve."""

    async def test_devuelve_un_vector_por_texto(self) -> None:
        falso = EmbeddingsFalsos(dimension=4)
        cliente = ClienteDeEmbeddings(_settings(), cliente=falso)

        vectores = await cliente.embeber(["uno", "dos"])

        assert len(vectores) == 2
        assert all(len(vector) == 4 for vector in vectores)

    async def test_usa_el_modelo_configurado(self) -> None:
        falso = EmbeddingsFalsos()
        cliente = ClienteDeEmbeddings(_settings(EMBEDDINGS_MODEL_NAME="otro-modelo"), cliente=falso)

        await cliente.embeber(["texto"])

        assert falso.llamadas[0]["model"] == "otro-modelo"

    async def test_sin_textos_no_llama_al_servicio(self) -> None:
        falso = EmbeddingsFalsos()
        cliente = ClienteDeEmbeddings(_settings(), cliente=falso)

        assert await cliente.embeber([]) == []
        assert falso.llamadas == []


class TestDimensiones:
    """El tamaño del vector tiene que coincidir con la colección de Qdrant."""

    async def test_dimension_distinta_falla_claro(self) -> None:
        falso = EmbeddingsFalsos(dimension=8)
        cliente = ClienteDeEmbeddings(_settings(EMBEDDINGS_VECTOR_SIZE=4), cliente=falso)

        with pytest.raises(ErrorDependencia) as excinfo:
            await cliente.embeber(["texto"])

        assert "8 dimensiones" in str(excinfo.value.message)
        assert "EMBEDDINGS_VECTOR_SIZE" in str(excinfo.value.message)


class TestConfiguracion:
    """Sin clave, la memoria vectorial se apaga sola (D14)."""

    def test_sin_clave_no_esta_configurado(self) -> None:
        cliente = ClienteDeEmbeddings(_settings(OPENAI_API_KEY=""))

        assert cliente.configurado is False

    async def test_sin_clave_embeber_falla(self) -> None:
        cliente = ClienteDeEmbeddings(_settings(OPENAI_API_KEY=""))

        with pytest.raises(ErrorDependencia):
            await cliente.embeber(["texto"])

    async def test_sin_clave_embeber_uno_devuelve_none(self) -> None:
        cliente = ClienteDeEmbeddings(_settings(OPENAI_API_KEY=""))

        assert await cliente.embeber_uno("texto") is None

    async def test_un_fallo_del_servicio_no_propaga_en_embeber_uno(self) -> None:
        falso = EmbeddingsFalsos(error=RuntimeError("se cayó"))
        cliente = ClienteDeEmbeddings(_settings(), cliente=falso)

        assert await cliente.embeber_uno("texto") is None

    async def test_un_fallo_del_servicio_si_propaga_en_embeber(self) -> None:
        falso = EmbeddingsFalsos(error=RuntimeError("se cayó"))
        cliente = ClienteDeEmbeddings(_settings(), cliente=falso)

        with pytest.raises(ErrorDependencia):
            await cliente.embeber(["texto"])
