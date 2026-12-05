# AGENTS.md – Instrucciones para el agente de implementación

> **Léeme primero.** Este proyecto (`chatbot/`) es autocontenido: toda la información necesaria está en esta carpeta. No se requiere acceso al repositorio .NET (`formufacil-back`) para implementarlo; lo relevante de ese backend está resumido en `docs/00_CONTEXTO.md`.

## Qué es
**Agente** en Python (FastAPI) que responde en español preguntas sobre **registros de formularios** de FormuFácil consultando **SQL Server** (SQL-first) con *tool-calling* de **Azure OpenAI**. PostgreSQL guarda el estado del bot (sesiones, memoria, auditoría); Qdrant sirve la memoria de largo plazo (ambos en `docker-compose.yml`). Usuarios: los que tienen `cUsaChatbot='1'`. Arquitectura extensible de tools/artefactos para gráficos y descargas (Fase 9).

## Método de trabajo (Spec-Driven Development)
Orden de lectura obligatorio:
1. `docs/00_CONTEXTO.md` – dominio, backend, hallazgos verificados.
2. `docs/01_SPEC.md` – requisitos funcionales/no funcionales y criterios de aceptación (**fuente de verdad**).
3. `docs/02_DISENO.md` – arquitectura, estructura de carpetas, contratos de tools y API.
4. `docs/03_DATOS_SQL.md` – modelo de datos, SQL parametrizado permitido. **Y `docs/09_DICCIONARIO_DATOS.md`** – diccionario de datos (tipos, Anulado/Finalizado, reglas de respuesta): leer antes de escribir tools.
5. `docs/04_SEGURIDAD.md` – autenticación/autorización (crítico).
6. `docs/05_ENTORNO_DOCKER.md` – variables, Poetry, Docker Alpine 3.23.
   Y `migrations/README.md` – cómo se aprovisiona PostgreSQL y Qdrant en un entorno nuevo (Alembic o SQL puro).
7. `docs/06_TAREAS.md` – **backlog por fases; avanza de forma incremental aquí**.
8. `docs/07_GOLDEN_SET.md` – casos de prueba con resultados esperados.
9. `docs/10_RENDIMIENTO.md` – latencias, tokens y costos medidos, con las optimizaciones priorizadas.
10. `docs/11_INTEGRACION_FRONT.md` – contrato de la API para el cliente Angular 20. Y `client/README.md` – la demo del widget (medidas, cómo probarla y cómo llevarla al portal).
11. `docs/12_PILOTO.md` – guion del piloto: usuarios, qué se mide, umbrales de parada y qué se hace con lo que salga.
12. `docs/13_RUNBOOK.md` – **operación**: desplegar, revertir, rotar claves, límites de coste y alertas. Leerlo **antes** de tocar el servidor y al preparar cualquier cambio de versión (incluye el endurecimiento del puerto y el `proxy_buffering off` que necesita el SSE).

### Reglas
- Trabaja **una tarea a la vez** de `docs/06_TAREAS.md`, en orden. Al terminar: marca `[x]`, anota fecha y notas breves en la sección *Registro de avance* del mismo archivo.
- No avances de fase si no se cumple el **criterio de salida** de la fase actual.
- Si la spec y el código chocan, **actualiza la spec primero** (y deja constancia en `docs/08_DECISIONES.md`), luego el código.
- Cada tarea debe dejar `ruff`, `mypy` y `pytest` en verde.
- Las pruebas de integración **preparan su propio estado** y nunca dan por hecho una base limpia: si dependen de un agregado, lo acotan con datos propios (usuario, identificador). Ver **D63**.
- Commits/cambios pequeños; no mezcles fases.
- Si algo bloquea (ej. driver ODBC en Alpine), aplica el plan B documentado y regístralo.

### Reglas de seguridad no negociables
1. **El LLM nunca escribe SQL.** Solo llama tools con SQL fijo y parámetros enlazados (`docs/03_DATOS_SQL.md`).
2. El **usuario y los formularios habilitados** (`cUsaChatbot='1'`) los determina el servidor a partir del JWT + BD; **nunca** vienen del LLM ni del cuerpo de la petición. Los datos de registros se leen **solo** vía `UFN_FORMITEM` (cabecera) y `UFN_FORMITEM_DETALLE` (atributos) con `username_del_JWT` (las funciones de producción aplican la seguridad por registro); no replicar esa regla ni consultar tablas base.
2b. La memoria de largo plazo **no guarda valores de registros** y todo acceso a PG/Qdrant/artefactos se filtra por `username`.
3. Conexión a SQL Server **solo lectura**; no ejecutar DML/DDL jamás.
4. **No imprimir ni registrar secretos** (`.env` contiene claves reales). No commitear `.env`. No pegar valores de claves en documentación/logs.
5. Las respuestas numéricas salen **solo** de resultados de tools; el LLM no calcula ni inventa.

### Entorno de la máquina de desarrollo (al 2026-09-28)
- Windows, PowerShell. Python 3.11.9 local (por eso `pyproject` permite `>=3.11`). Docker 20.10. ODBC Driver 17 y 18 instalados. **Poetry no instalado** (T0.1).
- La BD remota del `.env` es accesible desde el equipo y sirve para pruebas de integración (solo SELECT).
