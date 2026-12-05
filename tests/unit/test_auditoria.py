"""Destinos de auditoría encadenados (T4.3).

El registro de tools admite **varios** destinos: el log estructurado (siempre) y, cuando hay
PostgreSQL, un buffer que se persiste al cerrar el turno. Estas pruebas fijan las dos reglas que
hacen que eso sea seguro: todos los destinos reciben la entrada y ninguno puede romper a los demás.
"""

from __future__ import annotations

import pytest

from app.tools.registry import (
    EntradaDeAuditoria,
    ToolRegistry,
    auditoria_compuesta,
    auditoria_estructurada,
    buffer_de_auditoria,
)

ENTRADA = EntradaDeAuditoria(
    tool="contar_registros", username="usuario@dominio.pe", ok=True, ms=12, request_id="req-1"
)


class TestAuditoriaCompuesta:
    """Encadenar destinos sin que uno tumbe a los otros."""

    def test_todos_los_destinos_reciben_la_entrada(self) -> None:
        primero: list[EntradaDeAuditoria] = []
        segundo: list[EntradaDeAuditoria] = []

        auditoria_compuesta(primero.append, segundo.append)(ENTRADA)

        assert primero == [ENTRADA]
        assert segundo == [ENTRADA]

    def test_un_destino_roto_no_impide_los_demas(self) -> None:
        """Ni pierde el rastro ni rompe la consulta del usuario."""

        def roto(_: EntradaDeAuditoria) -> None:
            raise RuntimeError("la base no responde")

        bueno: list[EntradaDeAuditoria] = []

        auditoria_compuesta(roto, bueno.append)(ENTRADA)

        assert bueno == [ENTRADA]

    def test_el_log_estructurado_puede_combinarse_con_un_buffer(self) -> None:
        buffer: list[EntradaDeAuditoria] = []

        auditoria_compuesta(auditoria_estructurada, buffer.append)(ENTRADA)

        assert buffer == [ENTRADA]

    def test_sin_destinos_no_falla(self) -> None:
        auditoria_compuesta()(ENTRADA)

    def test_los_destinos_ven_la_misma_entrada(self) -> None:
        """La entrada viaja por referencia: lo que anota un destino, lo ve el siguiente."""
        entrada = EntradaDeAuditoria(tool="x", username="u", ok=True, ms=1, request_id="req-2")
        vistos: list[int] = []

        def anota(registro: EntradaDeAuditoria) -> None:
            registro.filas = 7

        def comprueba(registro: EntradaDeAuditoria) -> None:
            vistos.append(registro.filas)

        auditoria_compuesta(anota, comprueba)(entrada)

        assert vistos == [7]


class TestBufferDeAuditoria:
    """El buffer que el turno persiste en PostgreSQL al terminar (T4.3)."""

    def test_acumula_las_entradas_del_turno(self) -> None:
        entradas, destino = buffer_de_auditoria()

        destino(ENTRADA)
        destino(ENTRADA)

        assert len(entradas) == 2

    def test_se_puede_pasar_al_registro_de_tools(self) -> None:
        """Es el destino que usa `construir_registro(auditoria=...)` en la API."""
        entradas, destino = buffer_de_auditoria()
        registro = ToolRegistry(capacidades=("data",), auditoria=destino)

        assert isinstance(entradas, list)
        assert callable(destino)
        assert registro.auditoria is destino


class TestContratoDeLaEntrada:
    """La entrada lleva lo que necesita la tabla `auditoria_tool` (y nada de la respuesta)."""

    def test_no_incluye_los_datos_de_la_respuesta(self) -> None:
        campos = set(EntradaDeAuditoria.__dataclass_fields__)

        assert {"tool", "username", "ok", "ms", "filas", "error", "parametros"} <= campos
        assert "data" not in campos

    def test_es_un_dataclass_con_valores_por_defecto_seguros(self) -> None:
        entrada = EntradaDeAuditoria(tool="x", username="u", ok=False, ms=0)

        assert entrada.filas == 0
        assert entrada.parametros == {}
        assert entrada.conversacion_id is None


@pytest.mark.parametrize("campo", ["tool", "username", "request_id", "conversacion_id"])
def test_campos_de_traza_presentes(campo: str) -> None:
    """Los campos con los que se reconstruye un incidente existen en la entrada."""
    assert campo in EntradaDeAuditoria.__dataclass_fields__
