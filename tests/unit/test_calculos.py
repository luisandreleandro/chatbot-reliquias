"""Operaciones de `calcular_entre_campos`, sin base de datos (T9.7).

La aritmética vive en funciones puras **porque es lo que se puede probar sin BD**, y porque el
punto de esta herramienta es que el cálculo lo haga el servidor: si el redondeo o el signo están
mal, la respuesta está mal aunque el SQL sea perfecto.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.tools.data.calculos import dias_entre, diferencia, porcentaje, total


class TestOperaciones:
    def test_diferencia_redondea_a_centimos(self) -> None:
        # El caso real: importe 5,077.54 menos importe neto 4,468.24.
        assert diferencia(Decimal("5077.54"), Decimal("4468.24")) == Decimal("609.30")

    def test_diferencia_conserva_el_signo(self) -> None:
        """Si el orden se invierte, el resultado también: el agente eligió el orden al preguntar."""
        assert diferencia(Decimal("4468.24"), Decimal("5077.54")) == Decimal("-609.30")

    def test_la_suma_no_arrastra_error_de_coma_flotante(self) -> None:
        # 0.1 + 0.2 en binario no es 0.3; con Decimal y cuantización, sí.
        assert total(Decimal("0.1"), Decimal("0.2")) == Decimal("0.30")

    def test_el_porcentaje_es_lo_que_representa_uno_sobre_otro(self) -> None:
        assert porcentaje(Decimal("4468.24"), Decimal("5077.54")) == Decimal("88.0")

    def test_porcentaje_sobre_cero_no_se_inventa(self) -> None:
        """No devuelve 0 (mentira) ni infinito (inservible): dice que no se puede."""
        assert porcentaje(Decimal("10"), Decimal("0")) is None

    def test_dias_entre_fechas_es_absoluto(self) -> None:
        """«¿Cuántos días hubo entre la emisión y el vencimiento?» espera un número no negativo.

        El usuario no controla en qué orden el agente pasa los campos, así que el orden no puede
        cambiar la respuesta.
        """
        emision = date(2026, 8, 4)
        vencimiento = date(2026, 8, 31)

        assert dias_entre(emision, vencimiento) == 27
        assert dias_entre(vencimiento, emision) == 27

    def test_dias_entre_el_mismo_dia(self) -> None:
        assert dias_entre(date(2026, 8, 4), date(2026, 8, 4)) == 0
