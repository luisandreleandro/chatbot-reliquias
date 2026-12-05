# Plan de implementación – Chatbot FormuFácil (SQL-first)

> **Documento de visión general.** La especificación detallada (SDD) y el backlog de tareas por fase están en `AGENTS.md` y `docs/00_…08_*.md`. En caso de discrepancia, **prevalecen `docs/`** (`01_SPEC.md`, `02_DISENO.md`, `06_TAREAS.md`). Las variables de Azure OpenAI y embeddings ya están definidas en `.env` (ver `docs/05_ENTORNO_DOCKER.md`).

Fecha: 2026-09-28 (revisado) · Stack: Python 3.12, Poetry, **FastAPI**, Azure OpenAI (Azure AI Foundry), SQL Server (existente), **PostgreSQL y Qdrant (en `docker-compose.yml`)**, Docker Alpine 3.23.

### Cambios de la revisión (2026-09-28)
1. **Seguridad por registro resuelta en BD:** `UFN_FORMITEM` en producción ya filtra por `@pUsername`. El bot la invoca siempre con el usuario del JWT y **no replica** la regla (D10). Se elimina el "modo directo" y la Fase de ACL en Python.
2. **Usuarios del bot = `cUsaChatbot='1'`** (D12): puerta de acceso (403 si no), y define los formularios consultables.
3. **`docker-compose.yml` con `postgres` (17-alpine) y `qdrant`** siempre activos (D11), con healthchecks y volúmenes.
4. **Agente** con registro de tools extensible y **artefactos** (D13): gráficos y descargas se agregan después (Fase 9) sin tocar el núcleo.
5. **Memoria de corto plazo (sesión: ventana + resumen + estado) y de largo plazo (por usuario: PG + Qdrant)** (D14).

## 1. Objetivo y alcance

Asistente conversacional para consultar **registros de formularios** (tabla dinámica EAV de FormuFácil) en lenguaje natural. Ejemplos objetivo:

| # | Pregunta | Tipo |
|---|----------|------|
| 1 | ¿Cuál es el monto bruto valorizado del item CHV0000000001? | Valor de campo por correlativo |
| 2 | ¿Cuántos registros tiene la contratista con RUC 20513338881? | Conteo filtrado por campo de cabecera |
| 3 | ¿Cuántos NO CUMPLE tiene el checklist CHV0000000001 en la sección COMPROMISOS SOCIALES? | Conteo checklist por item + grupo |
| 4 | ¿Cuántos NO APLICA tiene en total el checklist CHV0000000001? | Conteo checklist por item |
| 5 | ¿Cuántos comprobantes tienen estado RECHAZADO? | Conteo por estado (cabecera) |
| 6 | ¿Cuál es el comprobante de RECIBO POR HONORARIOS con mayor monto en dólares? | Extremo numérico con filtros por **valores mostrados de listas de selección** |
| 7 | ¿Cuántos comprobantes se registraron en agosto del 2026? | Conteo por mes (cabecera) |
| 8 | ¿Cuántos comprobantes del mes de agosto están afectos a detracción? | Cabecera ∩ atributo del detalle (mes + campo booleano) |

Los casos 5–8 son del formulario **1092 (Registro de Comprobantes)** y sus valores reales están en `docs/09_DICCIONARIO_DATOS.md §9.1` y `docs/07_GOLDEN_SET.md §C3`.

Fuera de alcance (v1): escritura/modificación de datos, generación de reportes PDF, voz.

## 2. Hallazgos de la revisión (verificados contra la BD real)

1. **Conexión**: `DATABASE_CHK_URL` (mssql+pyodbc, ODBC Driver 18) funciona desde el equipo de desarrollo. BD `BDCHK_FORMUFACIL`.
2. **Desde 2026-09-29 hay dos funciones** (diccionario completo en `docs/09_DICCIONARIO_DATOS.md`): `UFN_FORMITEM` = **cabecera** (1 fila por registro: `Estado`, `Anulado` SI/NO, `Finalizado` SI/NO, creador, fechas, `CodArea`, `CodEmpresa`) y `UFN_FORMITEM_DETALLE` = **atributos** con tipo (`NUMERIC`, `TEXT`, `USERLIST`, `CHECKLIST`, fecha/booleano por confirmar). Las respuestas deben respetar el tipo (números es-PE, fechas, Sí/No) y enunciar Anulado/Finalizado en lenguaje natural. Lo que sigue describe el **detalle** (modelo largo, una fila por campo): `CodItem, Correlativo, FechaRegistro, CodCampo, NombreCampo, EtiquetaCampo, TipoDato, Posicion, Valor, TieneListaSeleccion, ValorListaSeleccion, Grupo, OrdenGrupo, OrdenItem`.

### Listas de selección y nombres de campo (actualización 2026-09-29)
- `TieneListaSeleccion` = `SI`/`NO`; `ValorListaSeleccion` = **lo que ve el usuario** (`R1` → `RECIBO POR HONORARIOS`, `USD` → `Dólares americanos (USD)`). **Se filtra y se responde por el valor mostrado**, nunca por el código (D27).
- **`EtiquetaCampo` es el nombre del campo para el usuario** y puede ser una pregunta larga. El usuario pregunta por fragmentos ("los comprobantes que están **afectos a detracción**" → "¿El comprobante que está presentando está afecta a detracción?" = `SI`), así que la resolución de campos es **parcial y tolerante** (D29, RF-21).
- ⚠️ **La función duplica filas** en campos con lista mal formada (574 filas / 425 registros). Prohibido contar filas: `COUNT(DISTINCT CodItem)` (D28, RF-22).
   - `Posicion`: `CABECERA` | `CUERPO` (checklist) | `PIE`.
   - Checklist (`TipoDato='CHECKLIST'`, `Posicion='CUERPO'`): `Valor ∈ {CUMPLE, NO CUMPLE, NO APLICA}`; `Grupo` = sección (p. ej. `COMPROMISOS SOCIALES`, `MEDIO AMBIENTE`).
   - `Valor` es `VARCHAR(400)`, también para `NUMERIC` → hay que castear (`TRY_CAST(Valor AS DECIMAL(18,4))`).
   - Ejemplo real: form 1121 "Checklist de Cumplimiento": 3 items, 111 filas; RUC 20513338881 → 3 registros; `MONTOBRUTOVALORIZADO` de CHV0000000001 = 2580.
3. ✅ **Seguridad**: `docs/UFN_FORMITEM.sql` ya refleja la versión de producción (cabecera + puerta `cUsaChatbot='1'`). El bot delega en ella (y en `UFN_FORMITEM_DETALLE`) el acceso a los datos (ver §5). Pendiente: confirmar si existe un filtro adicional de visibilidad por registro además de `cUsaChatbot` (T2.2).
4. `dbo.USUARIOFORMULARIO(eCodForm, cUsername, cEsAdmin, cUsaChatbot)` ya existe → **`cUsaChatbot='1'` define quién usa el bot y sobre qué formularios**.
5. `dbo.FORMULARIO(eCodForm, cNombre, cPrefijo, cActivo, eCodEmpresa, …)` provee catálogo de formularios (ej. 1121 Checklist de Cumplimiento, 1092 Registro de Comprobantes, 1122 CAS, 1123 Gases Vehiculares).
6. El correlativo tiene prefijo por formulario (`cPrefijo`, ej. `CHV`) → permite **inferir el formulario** desde un correlativo sin pedirlo.
7. Herramientas locales: Python 3.11, Docker 20.10, ODBC 17/18; **Poetry no está instalado** (instalar en Fase 0).

## 3. Decisión de arquitectura: SQL-first, sin generar SQL libre

El LLM **no escribe SQL arbitrario**. Usa *function calling* sobre un conjunto pequeño de **herramientas (tools) parametrizadas y de solo lectura**; el SQL es fijo y los valores van como parámetros. Razones: seguridad (inyección, exfiltración entre usuarios), exactitud numérica y costo.

```mermaid
flowchart LR
  U[Cliente web/app] -->|JWT + pregunta| API[FastAPI /chat]
  API --> AUTH[Autorización: usuario, formularios permitidos]
  API --> ORQ[Agente FastAPI<br/>Azure OpenAI tool-calling]
  ORQ --> MEM[Memoria corto + largo plazo]
  ORQ --> REG[Registro de tools]
  REG --> T1[tools de datos]
  REG -.-> T2[Fase 9: gráficos, documentos]
  T1 --> SQL[(SQL Server<br/>UFN_FORMITEM con seguridad)]
  T2 --> ART[Artefactos]
  MEM --> PG[(PostgreSQL<br/>sesiones, memoria, auditoría, artefactos)]
  MEM --> QD[(Qdrant<br/>memoria de largo plazo)]
```

### Agente y memoria (resumen; detalle en `docs/02_DISENO.md §1`)
- **Agente:** bucle razonar → tool → observar con límite de iteraciones; tools declarativas auto-registradas (`capability`, `args_model`, `run`); `result_ref` para encadenar tools sin que el LLM reescriba cifras; `ToolResult.artifacts` + `GET /v1/artifacts/{id}` para gráficos/archivos futuros.
- **Corto plazo:** últimos N turnos + resumen rodante + estado de trabajo (formulario/registro/sección activos) en PostgreSQL.
- **Largo plazo:** preferencias, alias, hechos y resúmenes por usuario en PostgreSQL + embeddings en Qdrant (filtro `username` obligatorio); editable/borrable; **nunca guarda valores de registros**.

### Uso de Qdrant
- Las preguntas sobre datos son **exactas/estructuradas → SQL puro** (Qdrant no interviene en las cifras).
- Qdrant **sirve la memoria de largo plazo** (recuperación semántica por usuario) desde la Fase 4, con fallback a PostgreSQL (`pg_trgm`) si no está disponible.
- Opcional (Fase 6): colección `catalogo_campos` para sinónimos de campos/secciones y texto libre; en v1 `buscar_campo` usa `rapidfuzz`.

### Uso de PostgreSQL (propio del bot)
Sesiones y mensajes (memoria de corto plazo: ventana, resumen, estado), `memoria_usuario` (fuente de verdad del largo plazo), metadatos de `artefacto`, auditoría de tool-calls (quién, herramienta, parámetros, filas, latencia, tokens), feedback 👍/👎.

## 4. Diseño de herramientas (tools)

Todas reciben `cod_form` (resuelto o explícito) y el usuario autenticado inyectado por el servidor (nunca por el LLM).

| Tool | Parámetros | SQL base (parametrizado) |
|------|-----------|--------------------------|
| `listar_formularios` | – | `FORMULARIO` ∩ `USUARIOFORMULARIO` del usuario |
| `buscar_campo` | `cod_form`, `texto` | catálogo de `NombreCampo/EtiquetaCampo/Grupo` (difuso) |
| `obtener_valor_campo` | `correlativo`, `campo` | `WHERE Correlativo=? AND NombreCampo=?` |
| `contar_registros` | `cod_form`, `campo`, `valor`, `[desde,hasta]` | `COUNT(DISTINCT CodItem)` con `NombreCampo=? AND Valor=?` |
| `contar_checklist` | `correlativo?`, `cod_form`, `resultado ∈ {CUMPLE,NO CUMPLE,NO APLICA}`, `grupo?` | `TipoDato='CHECKLIST' AND Valor=? [AND Grupo=?]` |
| `agregar_campo_numerico` | `cod_form`, `campo`, `op ∈ {SUM,AVG,MIN,MAX}`, filtros | `TRY_CAST(Valor AS DECIMAL)` |
| `detalle_registro` | `correlativo` | cabecera completa (límite de filas) |
| `contar_registros_estado` | `estado?`, `anulado?`, `finalizado?`, `creador?`, `desde?`, `hasta?` | **cabecera**: total + desglose anulados/finalizados |
| `estado_registro` / `listar_registros` | `correlativo` / filtros + `limite` | **cabecera**: estado, anulado, finalizado, fechas, creador |
| `recordar` / `olvidar` | `texto`, `tipo` / `consulta` | memoria de largo plazo del usuario |
| *(Fase 9)* `crear_grafico`, `exportar_datos` | `result_ref`s, tipo/formato | artefactos (imagen/spec, CSV/XLSX/PDF) |

> Todas las lecturas de datos usan `UFN_FORMITEM` (cabecera) o `UFN_FORMITEM_DETALLE` (atributos) con `username_del_JWT`; los resultados llevan el tipo y un texto ya formateado (`catalog/datatypes.py`); el SQL de esta tabla ya no lleva filtros de visibilidad propios.

Reglas comunes: `TOP` máximo (p. ej. 200), timeout de consulta, lista blanca de columnas/operaciones, `Grupo`/`NombreCampo` validados contra el catálogo (evita alucinaciones: si no existe → pedir aclaración con sugerencias).

Mapeo de las 4 preguntas:
1. `obtener_valor_campo(CHV0000000001, MONTOBRUTOVALORIZADO)` → 2580 USD (moneda desde campo `MONEDA`).
2. `contar_registros(1121, EMPRESACONTRATISTA, '20513338881')` → 3.
3. `contar_checklist(CHV0000000001, 'NO CUMPLE', 'COMPROMISOS SOCIALES')`.
4. `contar_checklist(CHV0000000001, 'NO APLICA')`.

## 5. Seguridad y autorización (crítico)

1. **Autenticación**: JWT de FormuFácil (mismo secreto/issuer que `FormuFacil.API`). Se extrae `username`.
2. **Puerta de acceso**: solo usuarios activos con `USUARIOFORMULARIO.cUsaChatbot='1'` (403 en otro caso). Formularios consultables = los que tienen el flag. Toda tool valida `cod_form ∈ habilitados`.
3. **Visibilidad de registros**: la aplica `UFN_FORMITEM` en producción con `@pUsername`. El bot no replica la regla; falla cerrado ante error; 0 filas ≡ "no encontrado". Tests con dos usuarios de distinto alcance.
3b. **Aislamiento de memoria y artefactos**: todo acceso a PG/Qdrant/artefactos filtrado por `username` (helper único + tests).
4. Usuario SQL **solo lectura** dedicado (`db_datareader` + EXECUTE/SELECT sobre la función/vistas). Hoy `.env` usa `checklist`: verificar sus permisos y crear `chatbot_ro`.
5. Secretos solo por variables de entorno/Key Vault; `.env` fuera de git (añadir a `.gitignore` y **rotar la contraseña**, pues está en texto plano en el repositorio de trabajo).
6. Defensa contra *prompt injection*: valores de BD tratados como datos, nunca como instrucciones; el usuario se inyecta en servidor; rate limiting por usuario; límite de tokens y filas.
7. Auditoría completa en PostgreSQL; enmascarar datos sensibles en logs.

## 6. Estructura del proyecto

```
chatbot/
├─ pyproject.toml            # Poetry
├─ poetry.lock
├─ Dockerfile                # Alpine 3.23, multi-stage
├─ docker-compose.yml        # chatbot + postgres + qdrant (creado)
├─ .env / .env.example
├─ app/
│  ├─ main.py                # FastAPI
│  ├─ config.py              # pydantic-settings
│  ├─ api/                   # routers: chat, health, feedback
│  ├─ core/                  # auth (JWT), logging, rate limit
│  ├─ db/
│  │  ├─ sqlserver.py        # SQLAlchemy + pyodbc (solo lectura)
│  │  └─ postgres.py         # SQLAlchemy async + Alembic
│  ├─ agent/                 # runtime del agente, contexto, prompts
│  ├─ memory/                # corto plazo, largo plazo, extractor, resumen
│  ├─ llm/                   # cliente Azure OpenAI, embeddings
│  ├─ tools/                 # registro + tools (data/, memory/, futuras charts/, exports/)
│  ├─ artifacts/             # almacenamiento de gráficos/archivos
│  ├─ catalog/               # catálogo formularios/campos/grupos
│  └─ vector/                # Qdrant (memoria; catálogo opcional)
├─ migrations/               # Alembic (Postgres)
├─ tests/                    # unit, integración, golden set
└─ docs/                     # funciones SQL, CSV ejemplo, diccionario de datos (09), decisiones
```

Dependencias (pyproject): `fastapi`, `uvicorn`, `pydantic-settings`, `sqlalchemy`, `pyodbc`, `asyncpg`/`psycopg`, `alembic`, `openai` (cliente Azure), `pyjwt`, `structlog`, `tenacity`, `slowapi`; opcional `qdrant-client`; dev: `pytest`, `pytest-asyncio`, `ruff`, `mypy`.

## 7. Fases

### Fase 0 – Preparación (0.5 d)
- Instalar Poetry; `poetry init` con Python 3.12; configurar `ruff`/`mypy`/`pytest`.
- Crear `.env.example`; añadir `.env` a `.gitignore`; rotar credencial.
- Provisionar en Azure AI Foundry: despliegue de modelo de chat (p. ej. `gpt-4o`/`gpt-4.1-mini`) y, si hay Fase 6, `text-embedding-3-small`. Variables: `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY`, `AZURE_OPENAI_DEPLOYMENT`, `AZURE_OPENAI_API_VERSION`.
- **Spike Alpine**: confirmar que `msodbcsql18` (paquete apk de Microsoft, musl) instala en Alpine 3.23 con `pyodbc`. Plan B si no: `python-tds`/`pymssql` (FreeTDS) o base `python:3.12-alpine`.
- **Criterio de salida**: `poetry install` OK; ping a SQL Server y a Azure OpenAI desde script.

### Fase 1 – Acceso a datos y catálogo (1–2 d)
- Módulo `db/sqlserver.py` (pool, timeout, solo lectura, parámetros).
- Repositorio `formitem_repo` (cabecera) y `detalle_repo` (atributos); `catalog/datatypes.py` (tipos, booleanos SI/NO, "sin dato"); descubrir `TipoDato` y `Estado` reales; casteo numérico seguro; normalización (acentos, mayúsculas, RUC/correlativo con regex).
- Catálogo: formularios, campos (`NombreCampo/EtiquetaCampo/TipoDato/Grupo`), valores de checklist; caché con TTL.
- Resolución correlativo → formulario por `cPrefijo`.
- **Criterio de salida**: pruebas de integración reproducen las 4 respuestas esperadas contra la BD real (2580; 3; conteos checklist coincidentes con el CSV de ejemplo).

### Fase 2 – Acceso al bot y seguridad (0.5 d)
- Puerta de acceso `cUsaChatbot='1'` + usuario activo; `UserContext`.
- Usuario SQL solo lectura (`chatbot_ro`) con `SELECT` sobre lo necesario y la función.
- Tests con dos usuarios de distinto alcance sobre `UFN_FORMITEM` (la seguridad de registros ya está en BD).
- **Criterio de salida**: usuario sin flag → 403; usuarios distintos ven datos distintos; sin fugas.

### Fase 3 – Tools + agente (2–3 d)
- Base extensible de tools (`Tool`, registro, capacidades, `ToolResult` con artefactos y `result_ref`) y runtime del agente.
- Implementar tools de §4 con esquemas JSON estrictos (Pydantic).
- Prompt de sistema (español; solo responder con datos devueltos por tools; no inventar; pedir aclaración ante ambigüedad; formato de cifras y moneda).
- Bucle de *tool-calling* con máx. iteraciones, reintentos (`tenacity`), temperatura baja, manejo de "no encontrado".
- **Criterio de salida**: las 4 preguntas y ≥ 20 variantes de redacción responden correctamente (golden set).

### Fase 4 – API, memoria corto/largo plazo y persistencia (3–4 d)
- FastAPI: `POST /v1/chat` (SSE), `GET /health`, `/ready`, `POST /v1/feedback`, `/v1/memory`, `/v1/conversations`, `/v1/artifacts/{id}`.
- Postgres + Alembic: `conversacion`, `mensaje`, `memoria_usuario`, `artefacto`, `auditoria_tool`, `feedback`.
- Corto plazo: ventana + resumen rodante + estado de trabajo. Largo plazo: extractor, Qdrant `memoria_usuario`, `recordar`/`olvidar`, cierre por inactividad, fallback PG.
- JWT, rate limiting, CORS, logs estructurados con correlación.
- **Criterio de salida**: conversación multi-turno persistida y auditada; el bot recuerda preferencias en una sesión nueva y las olvida a pedido; aislamiento entre usuarios probado.

### Fase 5 – Contenedores y despliegue (1–2 d) — **implementada**
- `Dockerfile` multi-stage sobre `python:3.13.13-alpine3.23`: builder con Poetry (`poetry export --only main,vector`), runtime con `unixodbc`, `msodbcsql18`, usuario no-root, `HEALTHCHECK`.
- `docker-compose.yml` con `chatbot`, `postgres:17-alpine` y `qdrant`, red interna, volúmenes, healthchecks y migraciones al arrancar (`docker/entrypoint.sh`).
- `.github/workflows/ci.yml` (calidad, imagen + Trivy, arranque real). Queda pendiente la integración con el `docker-compose.yml` raíz del backend .NET.
- **Criterio de salida**: `docker compose up` levanta el bot y responde — **cumplido** (`/ready` en verde y un `/v1/chat` real con `scripts/smoke_api.py`).

### Fase 6 – Catálogo semántico en Qdrant (opcional, 2 d) — **implementada**
Qdrant ya está en uso para memoria (F4). Se implementó porque la búsqueda difusa resuelve por palabras y el usuario pregunta con las suyas.
- Colección `catalogo_campos` (etiqueta, nombre técnico, sección y valores de lista) con indexación **incremental** por `hash` del texto (`scripts/indexar_catalogo.py`).
- La búsqueda por significado es una **capacidad interna** con *fallback* dentro de `buscar_campo`; los números siguen saliendo siempre de SQL vía `UFN_FORMITEM`.
- **Criterio de salida**: mejora medible sin regresión de seguridad — **cumplido** (diffusa 1/5 y semántica 5/5 en cinco frases reales; el índice no puede ampliar el alcance del usuario).

### Fase 7 – Calidad, evaluación y observabilidad (continuo, 1–2 d inicial)
- Golden set (pregunta → tool esperada → valor esperado) ejecutado en CI; métricas de exactitud.
- Métricas: latencia, tokens/costo, tasa de "no sé", errores de tool; dashboards/alertas.
- Pruebas de seguridad: inyección en prompt, intento de acceder a formulario ajeno, límites de filas.
- **Criterio de salida**: ≥ 95 % de exactitud en golden set; sin fugas entre usuarios.

### Fase 8 – Integración con el frontend y salida a producción (1–2 d)
- Contrato de API para el widget de chat en la app web/móvil; manejo de errores y estados.
- Piloto con usuarios `cUsaChatbot='S'`; feedback; ajuste de prompts.
- Runbook, límites de costo en Azure, plan de rollback.

### Fase 9 – Herramientas avanzadas (futuro, 3–5 d)
Gráficos (`crear_grafico`: Vega-Lite + PNG), descarga de documentos (`exportar_datos`: CSV/XLSX/PDF), análisis (comparar, tendencias, top-N). Se implementan como tools nuevas sobre la infraestructura de artefactos; **no requieren cambios en el runtime del agente** (criterio de salida).

## 8. Cronograma estimado

| Fase | Duración | Dependencias |
|------|----------|--------------|
| 0 | 0.5 d | – |
| 1 | 1–2 d | 0 |
| 2 | 0.5 d | 1 |
| 3 | 2–3 d | 1, 2 |
| 4 | 3–4 d | 3 |
| 5 | 1–2 d | 4 |
| 6 | 2 d (opcional) | 4 |
| 7 | 1–2 d + continuo | 3 |
| 8 | 1–2 d | 4, 5, 7 |
| 9 | 3–5 d (futuro) | 4, 8 |

Total v1 (sin Fases 6 y 9): ~11–15 días.

## 9. Riesgos y mitigaciones

| Riesgo | Mitigación |
|--------|-----------|
| Entornos no productivos con la `UFN_FORMITEM` antigua (sin seguridad) | Usar siempre el `username` del JWT; probar seguridad contra prod/réplica; fallar cerrado |
| Memoria de largo plazo con datos sensibles/obsoletos o fuga entre usuarios | No guardar valores de registros; filtro `username` obligatorio; borrado por el usuario; tests |
| Tools futuras amplían superficie de ataque | Contrato de `Tool` con capacidades, límites y auditoría automática; artefactos con propietario y expiración |
| `msodbcsql18` en Alpine 3.23 no disponible/inestable | Spike en Fase 0; alternativa FreeTDS |
| Rendimiento: función de tabla multi-sentencia sobre EAV grande | Filtrar temprano por correlativo/campo; evaluar vista/función *inline* o índices; caché de catálogo |
| Alucinación de campos/valores | Validación contra catálogo; respuestas solo desde resultados de tools |
| `Valor` como texto (números, fechas) | `TRY_CAST` y tipado por `TipoDato` |
| Costo/latencia LLM | Modelo mini, prompts cortos, caché de catálogo, límites por usuario |
| Credenciales en `.env` versionado | `.gitignore`, rotación, Key Vault |

## 10. Preguntas abiertas (a confirmar con el equipo)

1. ~~Regla de visibilidad~~ **Resuelta**: `UFN_FORMITEM` de producción. Falta: script vigente y comportamiento sin acceso (T1.7).
2. ~~`cUsaChatbot`~~ **Resuelta**: usuarios con `'1'` usan el bot. Pendiente: quién lo administra.
3. ¿El bot atenderá un solo formulario (checklist 1121) o todos los de `FORMULARIO`? (define el alcance del catálogo)
4. ¿Autenticación: reutilizar JWT de FormuFácil o token de servicio?
5. ¿Modelo/región disponibles en Azure AI Foundry y cuota?
6. ¿Idiomas (el backend tiene textos multi-idioma) o solo español?
7. Memoria de largo plazo: ¿retención deseada y política de privacidad/consentimiento del usuario?
8. Gráficos/documentos (Fase 9): ¿formatos prioritarios (XLSX, PDF) y dónde se almacenarán los artefactos (volumen vs. Azure Blob)?
