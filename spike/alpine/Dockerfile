# Spike T0.5 – ¿se puede hablar con SQL Server desde Alpine con ODBC Driver 18?
#
# Hallazgo (2026-09-29): el repositorio `packages.microsoft.com/alpine/*` responde 403,
# PERO los paquetes `.apk` siguen publicados en `download.microsoft.com` con enlaces directos
# (receta funcional aportada por el equipo, sobre Alpine 3.22). Se verifica la firma con GPG
# antes de instalar, igual que en la receta original.
#
# Build:  docker build -f spike/alpine/Dockerfile -t chatbot-spike:mssql spike/alpine
#         docker build -f spike/alpine/Dockerfile --build-arg ALPINE_TAG=3.22 -t chatbot-spike:mssql322 spike/alpine
# Run:    docker run --rm --env-file .env chatbot-spike:mssql

ARG ALPINE_TAG=3.23
FROM alpine:${ALPINE_TAG}
ARG ALPINE_TAG

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ACCEPT_EULA=Y

SHELL ["/bin/sh", "-euxc"]

# Driver ODBC 18 + herramientas de línea de comandos, verificando la firma GPG.
RUN apk add --no-cache python3 py3-pip unixodbc curl gnupg \
    && export ARCH=amd64 \
    && curl -fSLO https://download.microsoft.com/download/fae28b9a-d880-42fd-9b98-d779f0fdd77f/msodbcsql18_18.5.1.1-1_${ARCH}.apk \
    && curl -fSLO https://download.microsoft.com/download/fae28b9a-d880-42fd-9b98-d779f0fdd77f/msodbcsql18_18.5.1.1-1_${ARCH}.sig \
    && curl -fSLO https://download.microsoft.com/download/7/6/d/76de322a-d860-4894-9945-f0cc5d6a45f8/mssql-tools18_18.4.1.1-1_${ARCH}.apk \
    && curl -fSLO https://download.microsoft.com/download/7/6/d/76de322a-d860-4894-9945-f0cc5d6a45f8/mssql-tools18_18.4.1.1-1_${ARCH}.sig \
    && curl -fsSL https://packages.microsoft.com/keys/microsoft.asc | gpg --import - \
    && gpg --verify msodbcsql18_18.5.1.1-1_${ARCH}.sig msodbcsql18_18.5.1.1-1_${ARCH}.apk \
    && gpg --verify mssql-tools18_18.4.1.1-1_${ARCH}.sig mssql-tools18_18.4.1.1-1_${ARCH}.apk \
    && apk add --allow-untrusted msodbcsql18_18.5.1.1-1_${ARCH}.apk \
    && apk add --allow-untrusted mssql-tools18_18.4.1.1-1_${ARCH}.apk \
    && rm -f ./*.apk ./*.sig

RUN python3 -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"
RUN pip install --no-cache-dir sqlalchemy pyodbc

COPY check_odbc.py /check_odbc.py

CMD ["python3", "/check_odbc.py"]
