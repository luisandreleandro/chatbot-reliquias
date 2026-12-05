# 05 – Entorno, configuración, Poetry y Docker

## 1. Variables de entorno
Existentes hoy en `chatbot/.env` (nombres; **valores secretos no se documentan**):

| Variable | Descripción / valor no secreto |
|---|---|
| `DATABASE_CHK_URL` | URL SQLAlchemy a SQL Server `BDCHK_FORMUFACIL` (ya válida) |
| `AZURE_OPENAI_API_KEY` | Clave del recurso Azure OpenAI (secreto) |
| `AZURE_OPENAI_API_VERSION` | `2024-12-01-preview` |
| `AZURE_OPENAI_ENDPOINT` | `https://afhsapps.cognitiveservices.azure.com/` |
| `AZURE_OPENAI_DEPLOYMENT_NAME` | `chk-formufacil-gpt-6-luna` (nombre del *deployment*; es el que se pasa como `model=` al SDK). Con function tools exige `reasoning_effort=none`: el cliente lo detecta y lo aplica solo (D46) |
| `AZURE_OPENAI_MODEL` | `gpt-5.4-mini` (informativo) |
| `OPENAI_API_KEY` | Clave OpenAI directa; **solo** embeddings (Fase 6) |
| `EMBEDDINGS_MODEL_NAME` | `text-embedding-3-small` |
| `EMBEDDINGS_VECTOR_SIZE` | `1536` |

A **añadir** (definir en `.env.example`, T0.3):
```
ENV=dev                      # dev|prod
LOG_LEVEL=INFO
CORS_ORIGINS=http://localhost:4200
JWT_KEY=                     # secreto compartido con la API .NET (pedir al equipo)
JWT_ISSUER=https://formufacil.com
JWT_AUDIENCE=FormufacilCollector
AUTH_DISABLED=false          # solo dev
DEV_USERNAME=mleandro@hypergis.pe
DEV_ADMIN=false              # en dev, concede el rol de administrador del contexto (T10.4)
POSTGRES_USER=chatbot        # usados por el compose
POSTGRES_PASSWORD=chatbot    # cambiar fuera de dev
POSTGRES_DB=chatbot
PG_DSN=postgresql+asyncpg://chatbot:chatbot@localhost:5432/chatbot   # local; en compose se sobrescribe a @postgres
CATALOG_TTL_SECONDS=600
PREWARM_ENABLED=true        # precalienta el catálogo al arrancar (T4.6)
PREWARM_USUARIOS=10         # a cuántos usuarios conocidos (por orden alfabético)
FORMITEM_CACHE_SECONDS=30
HISTORY_TURNS=8
HISTORY_TOKENS_BUDGET=6000
SESSION_IDLE_MINUTES=30
MAINTENANCE_MINUTES=30      # mantenimiento en segundo plano: cierra sesiones y purga artefactos (T8.6)
MEMORY_TOP_K=5
MEMORY_ENABLED=true
MEMORY_MIN_SCORE=0.35        # similitud mínima del índice vectorial para inyectar memoria (D51)
CATALOG_SEMANTIC_ENABLED=true  # catálogo semántico de campos (Fase 6): resolver por significado
CATALOG_SEMANTIC_MIN_SCORE=0.45 # similitud mínima para aceptar un campo del índice
CATALOG_SEMANTIC_TOP_K=8        # candidatos que se piden al índice en cada búsqueda
CATALOG_SEMANTIC_BATCH=64       # textos por llamada al embeber al indexar
CONTEXTO_MAX_CARACTERES=1500    # presupuesto del bloque de contexto por formulario en el prompt (Fase 10)
MAX_TOOL_ITERATIONS=8
MAX_ROWS=200
SQL_TIMEOUT_SECONDS=15
RATE_LIMIT_PER_MINUTE=30
MAX_BODY_BYTES=65536         # tope del cuerpo de una petición (T4.5)
FUZZY_THRESHOLD=80
VECTOR_ENABLED=true
QDRANT_URL=http://localhost:6333      # en compose: http://qdrant:6333
QDRANT_API_KEY=
TOOLS_ENABLED=data,memory,chart      # Fase 9: añadir export cuando exista
LLM_TIMEOUT_SECONDS=60               # timeout por llamada al modelo
LLM_MAX_RETRIES=3                    # reintentos ante 429/timeout/5xx
LLM_REASONING_EFFORT=low             # vacío = no enviarlo (deployments sin razonamiento)
LLM_TEMPERATURE=                     # vacío = no enviarla: el deployment solo acepta su default (D40)
ARTIFACTS_DIR=./data/artifacts
ARTIFACT_TTL_HOURS=24
ODBC_DRIVER=ODBC Driver 18 for SQL Server   # override opcional; ya es el default y el mismo en Alpine (D18)
```

## 2. Notas sobre el modelo `gpt-5.4-mini` en Azure
**Verificado el 2026-09-29 con `scripts/check_azure.py` (real):** el deployment acepta `max_completion_tokens`, `temperature` y `reasoning_effort="low"`, y **soporta tool calling**.
Se mantiene la recomendación de usar `max_completion_tokens` (no `max_tokens`) y temperatura baja. Cliente:
```python
from openai import AsyncAzureOpenAI
client = AsyncAzureOpenAI(azure_endpoint=ENDPOINT, api_key=KEY, api_version=API_VERSION)
resp = await client.chat.completions.create(model=DEPLOYMENT_NAME, messages=[...], tools=[...], max_completion_tokens=800)
```

## 3. Poetry
**Estado verificado (2026-09-29):** Poetry **2.4.1** instalado con `pip install --user poetry`. `poetry` **no** queda en el PATH de esta máquina → se invoca con **`python -m poetry`** (D19). `virtualenvs.in-project = true`; el entorno queda en `.venv` (Python 3.11.9 local).
- `pyproject.toml`: `requires-python = ">=3.11,<3.14"` (dev local 3.11.9; imagen Alpine 3.23 trae 3.12.14). Grupos: principal, `dev` y `vector` (`qdrant-client`). Se ejecuta `python -m poetry install --with dev,vector`.
- Comandos: `python -m poetry run pytest`, `python -m poetry run ruff check .`, `python -m poetry run mypy`, `python -m poetry run uvicorn app.main:app --reload`.
- Atajo: `.\tasks.ps1 check` (lint + typecheck + test), `check-db`, `check-azure`, `run`, `compose-up`.
- **Scripts:** se ejecutan como módulo (`python -m scripts.check_db`) porque el proyecto no se instala como paquete (`package-mode = false`) (D20).
- Herramientas configuradas en `pyproject.toml`: ruff (line-length 100, excluye `docs/`), mypy (strict sobre `app/` y `scripts/`), pytest (`asyncio_mode = "auto"`, `pythonpath = ["."]`, marcadores `unit`, `integration`, `security`, `golden`).

## 4. Dockerfile (Alpine 3.23) – lineamientos
> **Spike T0.5 resuelto (2026-09-29) — se usa el driver de Microsoft (D7, revisada).** El repositorio `packages.microsoft.com/alpine/<version>/prod/` responde **403** en todas sus rutas (el mismo host devuelve 200 para `/keys/microsoft.asc`), por lo que **no se puede** instalar con `apk add` desde el repo. **Pero los `.apk` siguen publicados en `download.microsoft.com` con enlace directo** (receta aportada por el equipo). Verificado en **Alpine 3.23** con `ODBC Driver 18 for SQL Server`: `SELECT 1 -> 1`, detalle de `CHV0000000001` → 37 filas, cabecera form 1121 → 3 registros. Se **descarta FreeTDS**, que fue solo el plan B provisional.

Evidencia: `spike/alpine/Dockerfile` + `check_odbc.py`, y el **`Dockerfile` de producción ya creado y verificado** (T5.1).

Multi-stage (implementado en `Dockerfile`):
0. Base: `python:3.13.13-alpine3.23` en ambas etapas (`ARG PYTHON_IMAGE`). **Fijada a versión exacta** para builds reproducibles (la etiqueta `3.13.9-*` no existe: 3.13.9 se publicó con alpine3.22; Alpine 3.23 trae 3.13.13).
1. **builder** (`alpine:3.23` o `python:3.13-alpine3.23`): `apk add curl gnupg unixodbc-dev build-base …`; **descargar los `.apk` del driver desde `download.microsoft.com`**, verificar la firma con GPG y `apk add --allow-untrusted`:
   ```sh
export ARCH=amd64
curl -fSLO https://download.microsoft.com/download/fae28b9a-d880-42fd-9b98-d779f0fdd77f/msodbcsql18_18.5.1.1-1_${ARCH}.apk
curl -fSLO https://download.microsoft.com/download/fae28b9a-d880-42fd-9b98-d779f0fdd77f/msodbcsql18_18.5.1.1-1_${ARCH}.sig
curl -fSLO https://download.microsoft.com/download/7/6/d/76de322a-d860-4894-9945-f0cc5d6a45f8/mssql-tools18_18.4.1.1-1_${ARCH}.apk
curl -fSLO https://download.microsoft.com/download/7/6/d/76de322a-d860-4894-9945-f0cc5d6a45f8/mssql-tools18_18.4.1.1-1_${ARCH}.sig
curl -fsSL https://packages.microsoft.com/keys/microsoft.asc | gpg --import -
gpg --verify msodbcsql18_18.5.1.1-1_${ARCH}.sig msodbcsql18_18.5.1.1-1_${ARCH}.apk
apk add --allow-untrusted msodbcsql18_18.5.1.1-1_${ARCH}.apk
   ```
   `ACCEPT_EULA=Y`. Después: `poetry export --only main -o requirements.txt` (o `poetry install --only main`) para construir el venv.
2. **runtime** (`alpine:3.23`): `apk add python3 unixodbc curl tzdata` (runtime de unixODBC, **no** se copian las `libodbc*` del builder) + `TZ=America/Lima`; copiar `COPY --from=builder /opt/microsoft/ /opt/microsoft/` (ahí vive `lib64/libmsodbcsql-18.5.so.1.1`) y `COPY --from=builder /etc/odbcinst.ini /etc/odbcinst.ini`; copiar el venv y `app/`; usuario no-root `app`; `EXPOSE 8000`; `HEALTHCHECK` a `/health`; `CMD ["uvicorn","app.main:app","--host","0.0.0.0","--port","8000"]`.
3. **Configuración del driver:** el `.apk` registra `[ODBC Driver 18 for SQL Server]` → `Driver=/opt/microsoft/msodbcsql18/lib64/libmsodbcsql-18.5.so.1.1` en `/etc/odbcinst.ini`. **El nombre del driver es el mismo en Windows y en el contenedor**, así que la `DATABASE_CHK_URL` del `.env` sirve tal cual (la variable `ODBC_DRIVER` de D18 queda como *override* opcional, no como requisito).
4. `.dockerignore` (ya creado): `.env`, `.venv`, `__pycache__`, `tests`, `docs`, `.git`, `spike`. **Con una excepción (T5.1):** `!docs/09_DICCIONARIO_DATOS.md`, porque el **prompt del sistema se construye con el bloque normativo de ese documento** en tiempo de ejecución. Sin él, el contenedor arranca y `/health` responde, pero **cada pregunta del chat devuelve 500** (verificado: fue el primer fallo real del despliegue, D56).
5. **Nunca** copiar `.env` a la imagen; pasar con `--env-file`/secretos.

**Ajustes de T5.1/T5.2 (verificados construyendo y levantando el contenedor):**
- **Dependencias: `poetry export --only main,vector`.** Con `--only main` la imagen se quedaba **sin `qdrant-client`** y la memoria de largo plazo perdía el índice vectorial en silencio (el bot seguiría respondiendo con el fallback `pg_trgm`).
- **Migraciones en el arranque:** `docker/entrypoint.sh` ejecuta `alembic upgrade head` antes de lanzar uvicorn (por eso la imagen copia `alembic.ini` y `migrations/`). Con `RUN_MIGRATIONS=false` se omite (réplicas adicionales). **Aviso:** dos réplicas migrando a la vez pueden chocar (Alembic no toma bloqueo): en el piloto hay una sola.
- **El prompt tiene que poder construirse:** `/ready` incluye el check `prompt` y el arranque registra un error `bloque_normativo_ausente` si falta el diccionario.
- `HEALTHCHECK` a `/health` (liveness, sin token). `/ready` **exige token** (comprueba la identidad del usuario), así que no sirve como sonda de orquestador; el apagado ordenado y la rotación se deciden con `/health` + el `smoke_api` con un token real.

## 5. docker-compose.yml – lineamientos
**Ya creado en `docker-compose.yml`.** Servicios: `chatbot` (build local, `env_file: .env`, `depends_on` postgres y qdrant *healthy*, puerto 8000, volumen `artifacts`), `postgres` (`postgres:17-alpine`, volumen `pgdata`, healthcheck `pg_isready`, puerto solo en loopback), `qdrant` (`qdrant/qdrant:v1.14.1`, volumen `qdrantdata`, puertos 6333/6334 solo loopback; **sin profile**, forma parte del stack). Red interna `chatbot-net`. La BD SQL Server es externa (no se levanta). En el compose, `PG_DSN` y `QDRANT_URL` del contenedor `chatbot` se sobrescriben para apuntar a los servicios internos. Desarrollo: `docker compose up -d postgres qdrant` + `uvicorn` local. Extensión `pg_trgm` se crea en la migración inicial (`CREATE EXTENSION IF NOT EXISTS pg_trgm`). Despliegue: definir `QDRANT__SERVICE__API_KEY` y contraseña PG por secretos. **En producción, con Nginx delante, el puerto del bot va en loopback (`127.0.0.1:8000:8000`) y el SSE exige `proxy_buffering off` en el proxy: ver `13_RUNBOOK.md §8`.** El compose ya usa loopback para el bot desde el 2026-09-30 (`8000:8000` lo dejaba accesible en todas las interfaces, sin TLS y saltándose el proxy).

**Verificado el 2026-09-29:** `docker compose up -d postgres qdrant` → ambos servicios en `running (healthy)`; `curl http://localhost:6333/readyz` → `all shards are ready`; `pg_isready` → `accepting connections`. (Docker 20.10.17, Compose v2.10.2.)

**Verificado el 2026-09-29 (T5.1–T5.3):** `docker compose up -d --build` levanta el stack completo; el contenedor aplica las migraciones (`0001`, `0002`) y crea las **7 tablas** hasta en una base **vacía** (probado con una base temporal), y `scripts/smoke_api` da OK: `/health`, `/ready` con `sqlserver`, `postgres`, `llm`, `prompt`, `embeddings` y `qdrant` en `true`, y un `/v1/chat` real con `contar_registros_estado`. El contenedor consume ~1.5 GB de imagen (Alpine + driver ODBC + dependencias).

> ⚠️ **Trampa detectada:** `docker compose` lee automáticamente el archivo `.env` del proyecto para interpolar variables y **su parser falla con un `$` literal** (`Invalid template`). Por eso las contraseñas de `.env` deben ir **URL-encoded** (`%24` = `$`), que además es la convención de SQLAlchemy (`03_DATOS_SQL.md §1`). Si una variable nueva contiene `$`, hay que codificarla o moverla fuera de `.env`.

## 6. Ejecución local rápida
```
poetry install --with dev,vector
.\tasks.ps1 compose-up                      # postgres + qdrant (SQL Server es externo)
.\tasks.ps1 db-upgrade                      # alembic upgrade head
.\tasks.ps1 indexar-catalogo                # índice semántico de campos (Fase 6, una vez)
.\tasks.ps1 run                            # http://localhost:8000/docs
# o todo en contenedores (las migraciones se aplican solas al arrancar):
.\tasks.ps1 compose-all                    # docker compose up -d --build
.\tasks.ps1 smoke                          # prueba de humo: /health, /ready y un /v1/chat real
```

**Comandos útiles de despliegue:** `python -m scripts.smoke_api` (salud + readiness + turno real,
contra cualquier URL con `--url` y con una pregunta propia con `--pregunta`),
`python -m scripts.indexar_catalogo [--listar]` (índice del catálogo semántico),
`python -m scripts.check_memoria --prueba-escritura` (ciclo completo de la memoria vectorial) y
`docker compose logs -f chatbot` (logs JSON en producción).

## 7. Comprobación rápida de BD (T0.6) – **VERIFICADA**
Script: `python -m poetry run python -m scripts.check_db` (o `.\tasks.ps1 check-db`).
```sql
SELECT * FROM dbo.UFN_FORMITEM_DETALLE(1121, 'mleandro@hypergis.pe') WHERE Correlativo='CHV0000000001';
SELECT TOP 5 * FROM dbo.UFN_FORMITEM(1092, 'mleandro@hypergis.pe');
```
Resultado verificado el 2026-09-29 desde la máquina de desarrollo (usuario de prueba `mleandro@hypergis.pe`): conexión OK; form 1092 → **426 registros** (CONTABILIZADO 351, RECHAZADO 36, RECIBIDO 31, ENVIADO 7, ANULADO 1); form 1121 → 3 registros; detalle de `CHV0000000001` → 37 filas con `MONTOBRUTOVALORIZADO`=2580. Detalle en `08_DECISIONES.md`.

## 8. Contenedores: PostgreSQL y Qdrant local
```
docker compose up -d postgres qdrant      # dependencias para desarrollo local
curl http://localhost:6333/readyz         # Qdrant listo
```

## 9. Aprovisionamiento en producción (PostgreSQL y Qdrant)
La base de datos y las colecciones del bot se preparan con los ficheros de `migrations/` (ver
`migrations/README.md`). Dos caminos, **el mismo esquema**:

```bash
# A) Alembic (lo normal; el contenedor ya lo hace al arrancar)
alembic upgrade head

# B) SQL puro, si el despliegue no ejecuta Python
psql -h <host> -U postgres -d postgres -f migrations/sql/00_base_de_datos_y_rol.sql
psql -h <host> -U <rol>   -d <db>     -f migrations/sql/01_esquema.sql
psql -h <host> -U <rol>   -d <db>     -f migrations/sql/02_marcar_esquema_en_alembic.sql
```

| Punto | Recordatorio |
|---|---|
| `02` | Solo si el esquema se creó con SQL puro **y** se va a arrancar con `RUN_MIGRATIONS=true`; si no, Alembic intenta recrear lo que ya existe |
| Qdrant | **Opcional**: el bot crea las colecciones solo. `migrations/qdrant/crear_colecciones.sh` las deja listas y añade los **índices de payload** (`username`, `cod_form`), que el código no crea |
| `DIMENSION` | Debe coincidir con `EMBEDDINGS_VECTOR_SIZE` (1536). El script comprueba la dimensión de una colección existente y **falla** si no coincide |
| Réplicas | Solo **una** instancia debe migrar: arranca una con `RUN_MIGRATIONS=true` y el resto con `false` (el entrypoint avisa en su cabecera) |
| Secretos | El rol y su contraseña no van en el repositorio: se pasan a `psql` con `-v` o se escriben por consola |
