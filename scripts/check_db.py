"""Verificación manual de conectividad a SQL Server (T0.6, solo lectura).

Comprueba que la cadena `DATABASE_CHK_URL` funciona y que las dos funciones de datos
responden con las filas esperadas. **Nunca imprime credenciales.**

Uso (desde la raíz del proyecto; `-m` permite importar el paquete `app`):
    poetry run python -m scripts.check_db
    poetry run python -m scripts.check_db --cod-form 1121 --correlativo CHV0000000001
    poetry run python -m scripts.check_db --cod-form-cabecera 1092

Referencia: docs/05_ENTORNO_DOCKER.md §7, docs/03_DATOS_SQL.md, docs/09_DICCIONARIO_DATOS.md
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import Engine, create_engine, text

from app.config import get_settings

DEFAULT_COD_FORM = 1121
DEFAULT_CORRELATIVO = "CHV0000000001"
DEFAULT_COD_FORM_CABECERA = 1092
DEFAULT_CAMPO = "MONTOBRUTOVALORIZADO"


def build_engine(dsn: str, timeout_seconds: int) -> Engine:
    """Crea un engine de solo lectura hacia SQL Server."""
    return create_engine(
        dsn,
        pool_pre_ping=True,
        pool_size=5,
        connect_args={"timeout": timeout_seconds},
    )


def fetch(engine: Engine, sql: str, params: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Ejecuta una consulta parametrizada y devuelve las filas como diccionarios."""
    with engine.connect() as connection:
        result = connection.execute(text(sql), dict(params))
        return [dict(row) for row in result.mappings()]


def check_connection(engine: Engine) -> bool:
    """Comprueba que la conexión responde a un `SELECT 1`."""
    rows = fetch(engine, "SELECT 1 AS ok", {})
    return bool(rows) and rows[0].get("ok") == 1


def check_cabecera(engine: Engine, cod_form: int, username: str) -> int:
    """Cuenta los registros (cabecera) del formulario y muestra el desglose por estado."""
    rows = fetch(
        engine,
        """
        SELECT COUNT(*) AS total,
               SUM(CASE WHEN Anulado = 'SI' THEN 1 ELSE 0 END)    AS anulados,
               SUM(CASE WHEN Finalizado = 'SI' THEN 1 ELSE 0 END) AS finalizados
        FROM dbo.UFN_FORMITEM(:cod_form, :username)
        """,
        {"cod_form": cod_form, "username": username},
    )
    total = int(rows[0]["total"] or 0) if rows else 0
    print(f"  cabecera form {cod_form}: total={total}")

    if total:
        desglose = fetch(
            engine,
            """
            SELECT Estado,
                   COUNT(*) AS n,
                   SUM(CASE WHEN Anulado = 'SI' THEN 1 ELSE 0 END)    AS anulados,
                   SUM(CASE WHEN Finalizado = 'SI' THEN 1 ELSE 0 END) AS finalizados
            FROM dbo.UFN_FORMITEM(:cod_form, :username)
            GROUP BY Estado
            ORDER BY n DESC
            """,
            {"cod_form": cod_form, "username": username},
        )
        for row in desglose:
            print(
                f"    Estado={row['Estado']!s:<12} n={row['n']:<5}"
                f" anulados={row['anulados']} finalizados={row['finalizados']}"
            )
    return total


def check_detalle(
    engine: Engine, cod_form: int, username: str, correlativo: str, campo: str
) -> int:
    """Cuenta las filas de detalle del registro y muestra un campo de ejemplo."""
    rows = fetch(
        engine,
        """
        SELECT COUNT(*) AS filas
        FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
        WHERE Correlativo = :correlativo
        """,
        {"cod_form": cod_form, "username": username, "correlativo": correlativo},
    )
    filas = int(rows[0]["filas"] or 0) if rows else 0
    print(f"  detalle {correlativo}: {filas} filas")

    if not filas:
        return filas

    valor = fetch(
        engine,
        """
        SELECT NombreCampo, EtiquetaCampo, TipoDato, Posicion, Valor
        FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
        WHERE Correlativo = :correlativo AND NombreCampo = :campo
        """,
        {
            "cod_form": cod_form,
            "username": username,
            "correlativo": correlativo,
            "campo": campo,
        },
    )
    for row in valor:
        print(f"    {row['NombreCampo']} ({row['TipoDato']}) = {row['Valor']!r}")

    tipos = fetch(
        engine,
        """
        SELECT TipoDato, COUNT(*) AS n
        FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
        WHERE Correlativo = :correlativo
        GROUP BY TipoDato
        ORDER BY n DESC
        """,
        {"cod_form": cod_form, "username": username, "correlativo": correlativo},
    )
    for row in tipos:
        print(f"    TipoDato {row['TipoDato']:<10} n={row['n']}")
    return filas


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Define los argumentos de línea de comandos."""
    parser = argparse.ArgumentParser(description="Verifica la conectividad a SQL Server.")
    parser.add_argument("--cod-form", type=int, default=DEFAULT_COD_FORM)
    parser.add_argument("--cod-form-cabecera", type=int, default=DEFAULT_COD_FORM_CABECERA)
    parser.add_argument("--correlativo", default=DEFAULT_CORRELATIVO)
    parser.add_argument("--campo", default=DEFAULT_CAMPO)
    parser.add_argument("--username", default=None, help="Por defecto, DEV_USERNAME del .env")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Ejecuta las comprobaciones y devuelve el código de salida."""
    args = parse_args(argv)
    settings = get_settings()
    username = args.username or settings.dev_username
    dsn = settings.database_chk_url.get_secret_value()

    if not dsn:
        print("[FALLO] DATABASE_CHK_URL no está configurada.")
        return 1

    print(f"Usuario: {username}")

    try:
        engine = build_engine(dsn, settings.sql_timeout_seconds)

        if not check_connection(engine):
            print("[FALLO] La conexión no respondió a SELECT 1.")
            return 1
        print("[OK] Conexión a SQL Server establecida (SELECT 1).")

        filas_cabecera = check_cabecera(engine, args.cod_form_cabecera, username)
        filas_detalle = check_detalle(engine, args.cod_form, username, args.correlativo, args.campo)
        engine.dispose()
    except Exception as exc:
        print(f"[FALLO] {type(exc).__name__}: {exc}")
        return 1

    if filas_detalle == 0:
        print(
            f"[FALLO] {args.correlativo} no devolvió filas de detalle."
            " ¿El usuario tiene cUsaChatbot='1' en el formulario"
            f" {args.cod_form}?"
        )
        return 1

    if filas_cabecera == 0:
        print(
            f"[AVISO] El formulario {args.cod_form_cabecera} no devolvió registros"
            " para este usuario (puede no estar habilitado)."
        )

    print("[OK] Comprobaciones completadas.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
