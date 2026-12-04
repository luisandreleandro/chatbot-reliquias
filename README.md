# FormuFácil Chatbot

**Agente** en Python (FastAPI) para consultar en lenguaje natural los **registros de formularios** de FormuFácil. **SQL-first**: el LLM (Azure OpenAI) solo invoca herramientas parametrizadas de solo lectura sobre SQL Server (`UFN_FORMITEM` cabecera y `UFN_FORMITEM_DETALLE` atributos, que ya aplican la seguridad por usuario en producción). Usuarios: quienes tienen `cUsaChatbot='1'`. Memoria de corto plazo (sesión) y largo plazo (usuario) en PostgreSQL + Qdrant. Diseñado para añadir tools (gráficos, descargas) sin cambiar el núcleo.

> Estado: **Fases 0–6 implementadas** (F0 entorno, F1 catálogo, F2 seguridad, F3 agente + golden set, F4 API/memoria/PostgreSQL, F5 contenedores, F6 catálogo semántico). El chat ya se puede probar por HTTP; ver `docs/06_TAREAS.md` para el avance detallado y las fases 7–9 pendientes.

## Si eres un agente/desarrollador nuevo
1. Lee `AGENTS.md` y luego los documentos de `docs/` en orden (00 → 08).
2. Trabaja el backlog `docs/06_TAREAS.md` tarea por tarea.

## Documentación
| Archivo | Contenido |
|---|---|
| `AGENTS.md` | Reglas de trabajo y orden de lectura |
| `PLAN_IMPLEMENTACION_CHATBOT.md` | Visión general y fases |
| `docs/00_CONTEXTO.md` | Dominio FormuFácil, tablas, hallazgos verificados |
| `docs/01_SPEC.md` | Requisitos, historias, criterios de aceptación, riesgos |
| `docs/02_DISENO.md` | Arquitectura, estructura, contratos de tools y API |
| `docs/03_DATOS_SQL.md` | SQL permitido y reglas de datos |
| `docs/04_SEGURIDAD.md` | Autenticación, autorización, secretos |
| `docs/05_ENTORNO_DOCKER.md` | Variables, Poetry, Dockerfile Alpine 3.23, compose |
| `docs/06_TAREAS.md` | Backlog por fases (SDD) |
| `docs/07_GOLDEN_SET.md` | Casos de prueba con resultados esperados |
| `QUESTIONS_TEST_CHATBOT.md` | **Checklist manual de pruebas**: 106 preguntas agrupadas por formulario, con su valor esperado |
| `docs/08_DECISIONES.md` | ADRs y preguntas abiertas |
| `docs/09_DICCIONARIO_DATOS.md` | **Diccionario de datos** de `UFN_FORMITEM` (cabecera) y `UFN_FORMITEM_DETALLE` (atributos), tipos y reglas de respuesta (Anulado/Finalizado) |
| `docs/10_RENDIMIENTO.md` | Latencias, tokens y costos medidos, y optimizaciones priorizadas |
| `docs/11_INTEGRACION_FRONT.md` | **Contrato de la API para el front** (auth, endpoints, SSE, errores, límites) |
| `docs/12_PILOTO.md` | **Guion del piloto**: a quién, qué se le pide, qué se mide y cuándo parar |
| `client/` | Demo del widget en **Angular 20** (icono flotante + panel de chat) y su README |
| `migrations/` | Migraciones de Alembic y (`sql/`, `qdrant/`) el aprovisionamiento de PostgreSQL y Qdrant para producción, con su `README.md` |
| `docs/UFN_FORMITEM*.sql`, `docs/UFN_FORMITEM*_SAMPLE.csv` | Funciones y datos de ejemplo |

## Ejemplos de preguntas soportadas
- ¿Cuál es el monto bruto valorizado del item CHV0000000001?
- ¿Cuántos registros tiene la contratista con RUC 20513338881?
- ¿Cuántos NO CUMPLE tiene el checklist CHV0000000001 en la sección COMPROMISOS SOCIALES?
- ¿Cuántos NO APLICA tienen en total el checklist CHV0000000001?
- ¿Está anulado o finalizado el registro COM1000000011? ¿Cuántos registros rechazados hay?
- ¿Cuál es el comprobante de RECIBO POR HONORARIOS con mayor monto en dólares?
- ¿Cuántos comprobantes del mes de agosto están afectos a detracción?

## Configuración
Copiar `.env.example` → `.env` (nunca commitear). Variables en `docs/05_ENTORNO_DOCKER.md`.

## Ejecución

### Desarrollo (host + dependencias en contenedores)
```
python -m poetry install --with dev,vector
.\tasks.ps1 compose-up          # postgres + qdrant (SQL Server es externo)
.\tasks.ps1 db-upgrade          # alembic upgrade head
.\tasks.ps1 run                 # uvicorn con recarga en http://127.0.0.1:8000
```

> `PG_DSN` en el `.env` debe apuntar a `localhost` para los comandos que se ejecutan **desde el
> host** (Alembic, pruebas, scripts); el `docker-compose.yml` lo reescribe a `postgres` para el
> contenedor de la API.

### Todo en contenedores
```
docker compose up -d --build     # o: .\tasks.ps1 compose-all
python -m poetry run python -m scripts.smoke_api    # o: .\tasks.ps1 smoke
```
El contenedor **aplica las migraciones al arrancar** (`docker/entrypoint.sh`): no hace falta un paso
manual. Con varias réplicas, arranca solo una con `RUN_MIGRATIONS=true` y el resto con `false`.

### Aprovisionar un entorno nuevo (PostgreSQL y Qdrant)
El esquema se puede crear con Alembic (`.\tasks.ps1 db-upgrade`) o con **SQL puro**, sin ejecutar
Python, desde `migrations/sql/`. Las dos vías producen el mismo esquema (comprobado con
`alembic check`), y las colecciones de Qdrant se pueden preparar de antemano con
`migrations/qdrant/crear_colecciones.sh` (opcional: el bot las crea solo). Instrucciones completas y
qué hace cada fichero en **`migrations/README.md`**.

### Catálogo semántico de campos (una vez por entorno)
`buscar_campo` resuelve primero por palabras (difuso) y, si no reconoce lo que dice el usuario, por
**significado**, usando un índice de los campos en Qdrant. Hay que construirlo (y reconstruirlo
cuando cambien etiquetas, secciones, valores de lista o se añada un formulario):

```
.\tasks.ps1 indexar-catalogo                    # todos los formularios del usuario del .env
python -m poetry run python -m scripts.indexar_catalogo --cod-form 1092
python -m poetry run python -m scripts.indexar_catalogo --listar       # ver qué hay indexado
```

Es **incremental**: la segunda pasada no vuelve a llamar al modelo de embeddings. Si el índice no
existe, `buscar_campo` sigue funcionando con la búsqueda difusa (y `/ready` lo informa).

`smoke_api` espera a que la API responda, comprueba `/ready` (SQL Server, PostgreSQL, modelo y
prompt) y hace **un turno real** de `/v1/chat`: es la forma rápida de validar un despliegue.

## Probar la API manualmente (disponible desde Fase 2)
Arranca el servidor y abre la documentación interactiva en <http://127.0.0.1:8000/docs>.

```
.\tasks.ps1 run          # o: python -m poetry run uvicorn app.main:app --reload
```

| Endpoint | Qué comprueba |
|---|---|
| `GET /health` | El proceso está vivo (liveness, sin token, no consulta dependencias) |
| `GET /ready` | Readiness: SQL Server, PostgreSQL, modelo, prompt y (informativo) Qdrant/embeddings. 503 si falta algo imprescindible |
| `GET /docs` | Documentación interactiva (solo en `ENV=dev`) |
| `GET /v1/me` | Valida el JWT y la puerta `cUsaChatbot`; devuelve los formularios habilitados |
| `POST /v1/chat` | **El chat**: `{cod_form, message, conversation_id?, stream?}` → respuesta con `tool_calls`, `artifacts`, `usage` y `request_id`. Con `stream=true`, SSE (`tool_start`, `tool_end`, `token`, `done`) |
| `GET/DELETE /v1/memory` · `DELETE /v1/memory/{id}` | Memoria de largo plazo propia (ver y borrar) |
| `GET /v1/artifacts/{id}` | Descarga de un artefacto propio (404 si no es tuyo o ha caducado) |
| `POST /v1/feedback` | Valoración de una respuesta (`rating` 1/-1/0) |
| `GET /v1/formularios/{cod_form}/campos` | Campos del formulario con etiqueta, tipo y valores de lista |

Para probar el chat con Postman hay una colección lista para importar:
`docs/postman/formufacil-chatbot.postman_collection.json` (incluye el multi-turno y el SSE).

Genera un token de prueba (mismo formato que el real: mismos claims y mismo `alg`; nunca imprime la clave):

```
python -m poetry run python -m scripts.make_token --curl                                # DEV_USERNAME del .env
python -m poetry run python -m scripts.make_token --username mochoa@agmr.ca --curl      # 200 (3 formularios)
python -m poetry run python -m scripts.make_token --username aarenas@agmr.ca --curl     # 403 (sin cUsaChatbot)
```

Comprueba un token **real** de la API .NET (responde VÁLIDO/401 y muestra los claims; sirve para confirmar que la clave del `.env` es la del backend):

```
python -m poetry run python -m scripts.make_token --verificar "<TOKEN>"
```

Mide **qué ve cada usuario** (formularios, registros y su desglose). Es la forma de comprobar el
alcance por registro/tipo de usuario (`docs/04_SEGURIDAD.md §3`):

```
python -m poetry run python -m scripts.check_alcance
python -m poetry run python -m scripts.check_alcance --username RUBEN.ROJO@MACONED.COM
```

Usuarios con el bot habilitado (2026-09-29):

| Usuario | Tipo | Formularios | Notas |
|---|---|---|---|
| `mleandro@hypergis.pe` | SUP | 1121, 1092 | Ve todo (tipo amplio) |
| `mochoa@agmr.ca` | TIC | 1121, 1092, 1116 | Ve todo (tipo amplio) |
| `RUBEN.ROJO@MACONED.COM` | COM | solo 1092 | **Restringido**: 23 de 426 registros |
| `vzuniga@hypersystemsac.com` | COM | solo 1127 `CMP1` | Otra empresa (8); 403 en el resto |
| `aarenas@agmr.ca` | CON | — | **Sin** `cUsaChatbot`: 403 |

Ejemplos con `curl`:

```
# Usuario habilitado → 200 con sus formularios
curl -H "Authorization: Bearer <TOKEN>" http://127.0.0.1:8000/v1/me

# Campos del formulario 1092 (incluye las listas de selección)
curl -H "Authorization: Bearer <TOKEN>" http://127.0.0.1:8000/v1/formularios/1092/campos

# Sin token → 401
curl -i http://127.0.0.1:8000/v1/me

# Formulario no habilitado → 403
curl -i -H "Authorization: Bearer <TOKEN>" http://127.0.0.1:8000/v1/formularios/1116/campos
```

> En PowerShell, `curl` es un alias de `Invoke-WebRequest`; usa `curl.exe` para estas órdenes.

## Pruebas
```
.\tasks.ps1 check              # puerta de calidad: ruff + ruff format --check + mypy + pytest
.\tasks.ps1 test-unit          # unitarias (sin red)
.\tasks.ps1 test-integration   # contra SQL Server real (solo SELECT)
.\tasks.ps1 test-golden        # golden set: 59 preguntas reales al agente (Azure + SQL Server)
.\tasks.ps1 smoke              # prueba de humo contra una API en marcha
.\tasks.ps1 check-memoria      # ciclo completo de la memoria vectorial (escribe, busca, borra)
.\tasks.ps1 indexar-catalogo   # construye/actualiza el índice semántico de campos (Fase 6)
.\tasks.ps1 informe-calidad    # informe desde la auditoría: latencia, tokens, «no sé» (T7.2)
```

Las de integración y el golden set necesitan la `DATABASE_CHK_URL` del `.env` accesible y, el golden,
credenciales de Azure; si no las hay se **saltan** solas. El golden **no** entra en `check` porque
cuesta **59 turnos reales** de LLM: se ejecuta a propósito. Las verdades del golden se **recalculan con
SQL** en cada ejecución (`tests/golden/verdades.py`), así que los datos de la BD pueden cambiar sin
romper las pruebas. Estado (2026-10-01): **59/59 (100 %)**, con el modelo `chk-formufacil-gpt-6-luna`.

Para probar **a mano** qué sabe responder el bot y qué no, `QUESTIONS_TEST_CHATBOT.md` tiene las 106
preguntas por formulario con su valor esperado y cómo mirar la traza de un turno que falle.
