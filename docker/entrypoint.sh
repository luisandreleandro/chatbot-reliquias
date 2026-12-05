#!/bin/sh
# Entrypoint del contenedor del chatbot (T5.2).
#
# Antes de atender peticiones aplica las migraciones de Alembic: el contenedor puede arrancar
# contra una base vacía y quedar listo solo, sin un paso manual que alguien pueda olvidar.
#
# Aviso de concurrencia: si se levantan **varias réplicas a la vez**, dos procesos pueden intentar
# migrar al mismo tiempo y uno fallará (Alembic no toma un bloqueo). En el piloto hay una réplica;
# para escalar, arranca una sola instancia, aplica las migraciones y levanta el resto con
# `RUN_MIGRATIONS=false` (o mueve las migraciones a un job previo del despliegue).
set -e

if [ "${RUN_MIGRATIONS:-true}" = "true" ]; then
    echo "[entrypoint] aplicando migraciones de Alembic contra PostgreSQL..."
    alembic upgrade head
    echo "[entrypoint] esquema al día"
else
    echo "[entrypoint] RUN_MIGRATIONS=false: se omiten las migraciones"
fi

exec "$@"
