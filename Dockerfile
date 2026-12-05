ARG PYTHON_IMAGE=python:3.13.13-alpine3.23

# =============================================================================
# Etapa 1 – builder: driver ODBC + dependencias de Python
# =============================================================================
FROM ${PYTHON_IMAGE} AS builder

# `download.microsoft.com` es el único origen disponible para estos paquetes.
ARG MSODBC_VERSION=18.5.1.1-1
ARG MSODBC_BASE_URL=https://download.microsoft.com/download/fae28b9a-d880-42fd-9b98-d779f0fdd77f
ARG ARCH=amd64

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ACCEPT_EULA=Y \
    PIP_DISABLE_PIP_VERSION_CHECK=1

SHELL ["/bin/sh", "-euxc"]

RUN apk add --no-cache curl gnupg build-base unixodbc-dev libffi-dev

# Driver ODBC 18: descarga + verificación de firma + instalación.
RUN curl -fSLO "${MSODBC_BASE_URL}/msodbcsql18_${MSODBC_VERSION}_${ARCH}.apk" \
    && curl -fSLO "${MSODBC_BASE_URL}/msodbcsql18_${MSODBC_VERSION}_${ARCH}.sig" \
    && curl -fsSL https://packages.microsoft.com/keys/microsoft.asc | gpg --import - \
    && gpg --verify "msodbcsql18_${MSODBC_VERSION}_${ARCH}.sig" "msodbcsql18_${MSODBC_VERSION}_${ARCH}.apk" \
    && apk add --allow-untrusted "msodbcsql18_${MSODBC_VERSION}_${ARCH}.apk" \
    && rm -f ./*.apk ./*.sig

WORKDIR /build

# Asegura pip con ultima version
RUN python -m pip install --no-cache-dir --upgrade "pip>=26.0"

# Venv que se copia al runtime. OJO: Poetry **no** instala en un entorno que solo esté en el PATH;
# respeta `VIRTUAL_ENV` y, si no lo encuentra, crea un virtualenv propio en la caché del builder
# (`/root/.cache/pypoetry/virtualenvs/...`). Ese entorno se queda en esta etapa y no viaja al
# runtime, asi que /opt/venv acabaria con Poetry y nada mas -> `alembic: not found` (y `uvicorn`
# tampoco existiria). Con `POETRY_VIRTUALENVS_CREATE=false` se le obliga a usar el entorno activo.
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH" \
    VIRTUAL_ENV="/opt/venv" \
    POETRY_VIRTUALENVS_CREATE=false \
    POETRY_NO_INTERACTION=1

# Se resuelve desde `pyproject.toml`, sin copiar `poetry.lock`: el build es autocontenido y no
# depende de que el lock este actualizado, a cambio de que cada build pueda traer versiones nuevas
# dentro de los rangos declarados. (Poetry genera su propio lock dentro de /build, que se descarta
# con la etapa.) Si en algun momento hace falta reproducibilidad exacta, copiar tambien el lock.
COPY pyproject.toml ./

# `--only main,vector,chart` explicito: sin el grupo `vector` no hay `qdrant-client` y la memoria de
# largo plazo se queda sin indice vectorial en silencio (el bot funcionaria con el fallback
# `pg_trgm`), y sin `chart` la tool de graficos responde `GRAFICO_NO_DISPONIBLE` en vez de dibujar.
RUN pip install --no-cache-dir "poetry==2.4.1" \
    && poetry install --only main,vector,chart --no-root

# =============================================================================
# Etapa 2 – runtime
# =============================================================================
FROM ${PYTHON_IMAGE} AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    TZ="America/Lima" \
    ODBC_DRIVER="ODBC Driver 18 for SQL Server"

# Runtime de unixODBC y librerías que necesita el driver de Microsoft.
RUN apk add --no-cache unixodbc curl libstdc++ krb5-libs openssl3 tzdata

# Driver (vive en /opt/microsoft/msodbcsql18/lib64) y su registro en unixODBC.
COPY --from=builder /opt/microsoft/ /opt/microsoft/
COPY --from=builder /etc/odbcinst.ini /etc/odbcinst.ini

# Dependencias de Python ya resueltas.
COPY --from=builder /opt/venv /opt/venv

RUN adduser -D -u 1001 app \
    && mkdir -p /app /data/artifacts \
    && chown -R app:app /app /data/artifacts

WORKDIR /app
COPY --chown=app:app app/ ./app/
# El prompt del sistema se construye con el bloque normativo de este documento: sin él, el chat
# responde 500 (las instrucciones del agente viven en la documentación, que es la fuente de verdad).
COPY --chown=app:app docs/09_DICCIONARIO_DATOS.md ./docs/09_DICCIONARIO_DATOS.md
# Migraciones: el entrypoint las aplica al arrancar (`alembic upgrade head`).
COPY --chown=app:app alembic.ini ./
COPY --chown=app:app migrations/ ./migrations/
COPY --chown=app:app docker/entrypoint.sh /usr/local/bin/entrypoint.sh

RUN chmod +x /usr/local/bin/entrypoint.sh

USER app
EXPOSE 8000

# Liveness: no consulta dependencias, así que un fallo de SQL Server o del modelo no hace que el
# orquestador reinicie el contenedor (`/ready` sí las comprueba, pero exige token y es para
# diagnóstico con la identidad del usuario).
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/health || exit 1

ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
