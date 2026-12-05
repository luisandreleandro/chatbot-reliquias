"""Límite de peticiones por usuario/IP (T4.5).

Protege al bot de dos cosas distintas:

1. **un usuario que dispara** (o el propio cliente Angular en un bucle): las peticiones se cuentan
   por `username` cuando hay token, porque la cuota es del usuario, no de la máquina desde la que
   entra;
2. **un anónimo insistiendo** contra los endpoints públicos: se cuenta por IP.

El algoritmo es una **ventana fija** de un minuto: sencillo de explicar (`RATE_LIMIT_PER_MINUTE`
por minuto) y suficiente para el objetivo (evitar abusos), a costa de permitir el doble de
peticiones a caballo entre dos ventanas. Se descartan las claves inactivas para que el diccionario
no crezca sin fin.

**Alcance:** el contador vive en el proceso. Con varias réplicas, cada una lleva su cuenta (el
límite efectivo se multiplica por el número de réplicas). Para una cuota global haría falta un
almacén compartido (Redis); queda anotado como limitación consciente, no como olvido.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

import structlog

_registro = structlog.get_logger("app.core.ratelimit")

#: Segundos de la ventana (un minuto, como dice la variable de entorno).
VENTANA_SEGUNDOS = 60.0
#: Cada cuánto se limpian las claves viejas (para no crecer sin control).
LIMPIEZA_SEGUNDOS = 300.0


@dataclass(slots=True)
class _Cuenta:
    """Peticiones de una clave dentro de la ventana en curso."""

    inicio: float
    usadas: int = 0


@dataclass(slots=True)
class LimiteDePeticiones:
    """Contador de ventana fija por clave (usuario o IP)."""

    limite: int = 30
    ventana: float = VENTANA_SEGUNDOS
    _cuentas: dict[str, _Cuenta] = field(default_factory=dict)
    _ultima_limpieza: float = 0.0

    def consumir(self, clave: str, *, ahora: float | None = None) -> bool:
        """Cuenta una petición. Devuelve `False` si la clave ya agotó su cuota."""
        if self.limite <= 0:  # límite desactivado (0 o negativo)
            return True
        momento = ahora if ahora is not None else time.monotonic()
        self._limpiar(momento)

        cuenta = self._cuentas.get(clave)
        if cuenta is None or momento - cuenta.inicio >= self.ventana:
            self._cuentas[clave] = _Cuenta(inicio=momento, usadas=1)
            return True

        if cuenta.usadas >= self.limite:
            return False
        cuenta.usadas += 1
        return True

    def espera(self, clave: str, *, ahora: float | None = None) -> int:
        """Segundos que faltan para que la clave vuelva a tener cuota (mínimo 1)."""
        momento = ahora if ahora is not None else time.monotonic()
        cuenta = self._cuentas.get(clave)
        if cuenta is None:
            return 0
        restante = self.ventana - (momento - cuenta.inicio)
        return max(1, int(restante + 0.999))

    def usadas(self, clave: str) -> int:
        """Peticiones consumidas en la ventana en curso (para diagnóstico y pruebas)."""
        cuenta = self._cuentas.get(clave)
        return cuenta.usadas if cuenta else 0

    def reiniciar(self) -> None:
        """Olvida todas las cuentas (pruebas y reinicio de la ventana)."""
        self._cuentas.clear()
        self._ultima_limpieza = 0.0

    def _limpiar(self, ahora: float) -> None:
        """Descarta las cuentas cuya ventana ya terminó."""
        if ahora - self._ultima_limpieza < LIMPIEZA_SEGUNDOS:
            return
        self._ultima_limpieza = ahora
        vencidas = [
            clave
            for clave, cuenta in self._cuentas.items()
            if ahora - cuenta.inicio >= self.ventana
        ]
        for clave in vencidas:
            del self._cuentas[clave]
        if vencidas:
            _registro.debug("cuentas_limpiadas", cuentas=len(vencidas))
