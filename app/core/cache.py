"""Caché en memoria con TTL para metadatos (catálogo, estados, valores de lista).

El catálogo cambia poco y consultarlo en cada turno es costoso (las funciones de SQL Server
son *multi-statement TVF*: materializan todo el formulario). Ver `docs/03_DATOS_SQL.md §3`.

No cachea datos de registros: solo metadatos y conteos agregados. La clave debe incluir
siempre el `username` (el catálogo visible depende del usuario).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Generic, TypeVar

K = TypeVar("K")
V = TypeVar("V")


class TTLCache(Generic[K, V]):
    """Caché de proceso con expiración por tiempo y tamaño acotado."""

    def __init__(self, ttl_seconds: float, *, max_entries: int = 512) -> None:
        if ttl_seconds < 0:
            raise ValueError("El TTL no puede ser negativo")
        self.ttl_seconds = ttl_seconds
        self._max_entries = max_entries
        self._items: dict[K, tuple[float, V]] = {}
        self._hits = 0
        self._misses = 0

    def get(self, key: K) -> V | None:
        """Devuelve el valor vigente, o `None` si no existe o caducó."""
        entrada = self._items.get(key)
        if entrada is None:
            self._misses += 1
            return None

        expira_en, valor = entrada
        if expira_en <= time.monotonic():
            self._items.pop(key, None)
            self._misses += 1
            return None

        self._hits += 1
        return valor

    def set(self, key: K, value: V) -> V:
        """Guarda un valor y lo devuelve (encadena con `return`)."""
        if len(self._items) >= self._max_entries:
            self._purge_expired()
            if len(self._items) >= self._max_entries:
                self._items.pop(next(iter(self._items)))
        self._items[key] = (time.monotonic() + self.ttl_seconds, value)
        return value

    def get_or_set(self, key: K, factory: Callable[[], V]) -> V:
        """Devuelve el valor cacheado o lo construye con `factory`."""
        actual = self.get(key)
        if actual is not None:
            return actual
        return self.set(key, factory())

    def invalidate(self, key: K | None = None) -> None:
        """Descarta una entrada concreta o toda la caché."""
        if key is None:
            self._items.clear()
        else:
            self._items.pop(key, None)

    def _purge_expired(self) -> None:
        ahora = time.monotonic()
        for clave in [k for k, (expira_en, _) in self._items.items() if expira_en <= ahora]:
            self._items.pop(clave, None)

    @property
    def stats(self) -> dict[str, int]:
        """Contadores para diagnóstico y medidas de latencia (T1.6)."""
        return {"hits": self._hits, "misses": self._misses, "entries": len(self._items)}
