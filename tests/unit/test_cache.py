"""Pruebas unitarias de `app.core.cache`."""

from __future__ import annotations

import time

import pytest

from app.core.cache import TTLCache


class TestTTLCache:
    """Comportamiento básico de la caché con TTL."""

    def test_guarda_y_devuelve(self) -> None:
        cache: TTLCache[str, int] = TTLCache(ttl_seconds=60)
        cache.set("a", 1)

        assert cache.get("a") == 1
        assert cache.get("b") is None

    def test_caduca(self) -> None:
        cache: TTLCache[str, int] = TTLCache(ttl_seconds=0.01)
        cache.set("a", 1)
        time.sleep(0.02)

        assert cache.get("a") is None

    def test_get_or_set_solo_construye_una_vez(self) -> None:
        cache: TTLCache[str, list[int]] = TTLCache(ttl_seconds=60)
        llamadas = 0

        def factory() -> list[int]:
            nonlocal llamadas
            llamadas += 1
            return [1, 2, 3]

        primero = cache.get_or_set("k", factory)
        segundo = cache.get_or_set("k", factory)

        assert primero == segundo == [1, 2, 3]
        assert llamadas == 1

    def test_invalidate_una_clave_o_todo(self) -> None:
        cache: TTLCache[str, int] = TTLCache(ttl_seconds=60)
        cache.set("a", 1)
        cache.set("b", 2)

        cache.invalidate("a")
        assert cache.get("a") is None
        assert cache.get("b") == 2

        cache.invalidate()
        assert cache.get("b") is None

    def test_respeta_el_tamano_maximo(self) -> None:
        cache: TTLCache[int, int] = TTLCache(ttl_seconds=60, max_entries=3)
        for indice in range(10):
            cache.set(indice, indice)

        assert cache.stats["entries"] <= 3

    def test_cuenta_aciertos_y_fallos(self) -> None:
        cache: TTLCache[str, int] = TTLCache(ttl_seconds=60)
        cache.set("a", 1)

        cache.get("a")
        cache.get("z")

        assert cache.stats["hits"] == 1
        assert cache.stats["misses"] == 1

    def test_ttl_negativo_no_es_valido(self) -> None:
        with pytest.raises(ValueError, match="negativo"):
            TTLCache(ttl_seconds=-1)
