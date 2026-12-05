"""Spike T0.5: comprueba conectividad ODBC a SQL Server desde el contenedor Alpine.

No es parte de la aplicación: se ejecuta dentro de la imagen del spike.
Lee `DATABASE_CHK_URL` del entorno y **no imprime credenciales**.
"""

from __future__ import annotations

import os
import sys

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

COD_FORM = 1121
CORRELATIVO = "CHV0000000001"


def main() -> int:
    """Ejecuta las comprobaciones y devuelve el código de salida."""
    raw = os.environ.get("DATABASE_CHK_URL", "")
    if not raw:
        print("[FALLO] DATABASE_CHK_URL no está definida en el contenedor.")
        return 1

    url = make_url(raw)
    driver = os.environ.get("ODBC_DRIVER", "ODBC Driver 18 for SQL Server")
    print(f"host={url.host}:{url.port} db={url.database} user={url.username} driver={driver}")

    url = url.set(
        query={
            "driver": driver,
            "TrustServerCertificate": "yes",
            "TDS_Version": "7.4",
        }
    )

    try:
        engine = create_engine(url, pool_pre_ping=True)
        with engine.connect() as connection:
            print("SELECT 1 ->", connection.execute(text("SELECT 1")).scalar())

            usuario = os.environ.get("DEV_USERNAME", "")
            filas = connection.execute(
                text(
                    "SELECT COUNT(*) FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)"
                    " WHERE Correlativo = :correlativo"
                ),
                {"cod_form": COD_FORM, "username": usuario, "correlativo": CORRELATIVO},
            ).scalar()
            print(f"detalle {CORRELATIVO} -> {filas} filas")

            total = connection.execute(
                text("SELECT COUNT(*) FROM dbo.UFN_FORMITEM(:cod_form, :username)"),
                {"cod_form": COD_FORM, "username": usuario},
            ).scalar()
            print(f"cabecera form {COD_FORM} -> {total} registros")
        engine.dispose()
    except Exception as exc:
        print(f"[FALLO] {type(exc).__name__}: {str(exc)[:400]}")
        return 1

    print("[OK] ODBC + SQL Server funcionan desde el contenedor.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
