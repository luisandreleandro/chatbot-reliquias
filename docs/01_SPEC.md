# 01 – Especificación (SPEC)

Versión 1.0 · 2026-09-28 · Estado: aprobada para implementación v1

## 1. Objetivo
Permitir a usuarios autorizados de FormuFácil consultar en lenguaje natural (español) los **datos de registros de formularios**, obteniendo respuestas exactas calculadas por SQL.

## 2. Alcance
**Dentro (v1):** **agente** conversacional de solo lectura sobre registros: valor de un campo, conteos filtrados, conteos de checklist (por resultado y sección), agregaciones numéricas simples, listado/detalle acotado de registros, **memoria de corto plazo (sesión) y de largo plazo (por usuario)**, auditoría. Usuarios: solo quienes tienen `cUsaChatbot='1'`.
**Extensible (Fase 9, diseño listo desde v1):** herramientas adicionales mediante el registro de tools y el sistema de **artefactos**: generación de gráficos, descarga de documentos (Excel/CSV/PDF), etc.
**Fuera (v1):** escritura/edición de datos, aprobación de workflow, voz, multiformulario en una sola consulta, análisis de imágenes/adjuntos.
**Qdrant** forma parte del stack (memoria de largo plazo, catálogo semántico).

## 3. Historias de usuario y criterios de aceptación (EARS)
| ID | Historia | Criterio de aceptación |
|---|---|---|
| US-1 | Como usuario, pregunto el valor de un campo de un registro. | "¿Cuál es el monto bruto valorizado del item CHV0000000001?" → responde el valor exacto del campo `MONTOBRUTOVALORIZADO` (+ moneda si existe el campo `MONEDA`), p. ej. "2,580.00 USD". |
| US-2 | Cuento registros por valor de un campo de cabecera. | "¿Cuántos registros tiene la contratista con RUC 20513338881?" → cuenta `DISTINCT CodItem` cuyo campo etiquetado "Empresa contratista" = ese RUC. |
| US-3 | Cuento resultados de checklist por sección. | "¿Cuántos NO CUMPLE tiene el checklist CHV0000000001 en la sección COMPROMISOS SOCIALES?" → entero (0 si no hay). |
| US-4 | Cuento resultados de checklist en total. | "¿Cuántos NO APLICA tienen en total el checklist CHV0000000001?" → entero. |
| US-5 | Repregunto con contexto. | "¿Y en MEDIO AMBIENTE?" reutiliza item/resultado del turno previo. |
| US-6 | Recibo aclaraciones cuando algo es ambiguo o inexistente. | Correlativo/campo/sección inexistente → mensaje claro + sugerencias (nunca inventar). |
| US-7 | Solo veo datos que me corresponden. | Usuario sin permiso sobre el formulario/registro → "no tengo acceso / no encontrado" sin revelar existencia. |
| US-8 | Puedo dar feedback. | 👍/👎 con comentario, persistido. |
| US-12 | Cuento registros por estado. | "¿Cuántos registros rechazados hay en Registro de Comprobantes?" → conteo por `Estado`, con desglose de anulados/finalizados. "¿Cuántos están anulados?" → `Anulado='SI'`. |
| US-13 | Consulto el estado de un registro. | "¿Está anulado COM1000000011?" → "No está anulado (estado: rechazado, no finalizado)" en frase completa, no `NO` crudo. |
| US-14 | Las respuestas respetan el tipo de dato. | Numérico → `2,580.00 USD`; fecha → `dd/MM/yyyy`; booleano → "Sí/No"; vacío → "sin dato" (no 0); nunca se suma/promedia un campo no numérico. |
| US-9 | Solo usuarios habilitados usan el bot. | Usuario sin `cUsaChatbot='1'` en ningún formulario → 403 en `/v1/chat`. |
| US-15 | Selecciono un formulario en la web y el bot solo habla de ese formulario. | `cod_form` viene en la petición (lo elige la app Angular 20). Cualquier pregunta que no sea sobre **datos de ese formulario** (otro formulario, clima, código, cultura general) se rechaza cortésmente indicando el formulario activo y ofreciendo cambiar. **Nunca** responde con datos de otro formulario. |
| US-16 | Pregunto por valores de listas de selección. | "recibo por honorarios", "dólares", "bienes" → el bot resuelve el **valor mostrado** (`RECIBO POR HONORARIOS`, `USD`, `BIENES`) y responde con ese valor; el código (`R1`, `01`) solo se muestra si el usuario lo pide. |
| US-17 | Nombro el campo solo parcialmente. | "...los comprobantes que están afectos a detracción..." → resuelve `ELCOMPROBANTEQUEESTPRESENTANDO` (etiqueta "¿El comprobante que está presentando está afecta a detracción?") y filtra por `SI`. |
| US-18 | Pregunto por el extremo de un atributo. | "¿Cuál es el comprobante de RECIBO POR HONORARIOS con mayor monto en dólares?" → **COM1000000142 · 12,500.00 USD** (filtros por listas + `MAX` del importe). |
| US-10 | El bot recuerda lo que le dije antes, incluso en sesiones anteriores. | "Recuérdame que mi formulario principal es el 1121" → en una sesión nueva usa 1121 por defecto. "Olvídalo" borra ese recuerdo. |
| US-11 | (Fase 9) Pido un gráfico o un archivo. | "Gráfica de NO CUMPLE por sección de CHV…" → respuesta con `artifacts[]` (imagen/spec de gráfico) descargable; los datos provienen de tools. **Gráficos implementados (T9.1, D86)** y el ejemplo literal del enunciado **ya se responde** desde T9.17: `contar_checklist` con `por_seccion=true` devuelve el reparto (medido en `CHV0000000002`: COMPROMISOS SOCIALES 2, MEDIO AMBIENTE 1) y el gráfico **aparece sin que el usuario lo pida** cuando la respuesta es un reparto (T9.18). Queda pendiente la **descarga** de archivos (CSV/XLSX, T9.2). |

## 4. Requisitos funcionales
- **RF-1** Endpoint `POST /v1/chat` (JSON; opción SSE `stream=true`) con `message` y `conversation_id?`.
- **RF-2** **Agente** (bucle razonar → llamar tool → observar, máx. `MAX_TOOL_ITERATIONS` por turno) con *tool-calling*. Las tools se registran de forma declarativa (`02_DISENO.md §4`) y añadir una tool nueva no debe requerir cambios en el orquestador.
- **RF-11** **Memoria de corto plazo:** ventana de los últimos N turnos + resumen rodante + estado de trabajo (formulario/registro/filtros activos) por `conversation_id`.
- **RF-12** **Memoria de largo plazo** por `username`: preferencias, alias, hechos y resúmenes de sesiones previas, recuperables semánticamente (Qdrant) y editables/borrables por el usuario. Nunca almacena valores de registros de negocio.
- **RF-13** **Artefactos:** las tools pueden producir artefactos (`chart`, `file`, `table`) persistidos y servidos por `GET /v1/artifacts/{id}` con control de propietario. **Gráficos: hecho** (T9.1/T9.18): el cliente recibe el **objeto JSON del gráfico** (`{tipo, titulo, series}`) y lo dibuja, y el PNG queda como artefacto descargable; **descargas (CSV/XLSX/PDF): pendiente** (T9.2). La **retención es real** desde T8.6: una tarea de mantenimiento borra archivos y filas caducadas.
- **RF-14** Acceso al bot solo con `cUsaChatbot='1'` (`04_SEGURIDAD.md`).
- **RF-15** **Dos fuentes de datos:** `UFN_FORMITEM` (cabecera: estado, anulado, finalizado, creador, fechas) y `UFN_FORMITEM_DETALLE` (atributos con tipo). Las tools eligen la fuente; ver `09_DICCIONARIO_DATOS.md`.
- **RF-16** **Respuesta consciente del tipo:** el formateo depende de `TipoDato` (numérico, texto, fecha, booleano, checklist) según `09 §3.1`; tipos desconocidos se tratan como texto con aviso.
- **RF-17** **Estados SI/NO:** `Anulado` y `Finalizado` se interpretan y se enuncian en lenguaje natural (`09 §4`); los conteos informan el desglose de anulados/finalizados y no los omiten en silencio.
- **RF-18** El diccionario de datos se carga en el prompt (bloque `09 §8`) y en `catalog/datatypes.py`.
- **RF-19 Alcance restringido al formulario de la petición:** `cod_form` es obligatorio y define el **único** alcance del turno. Todas las tools reciben ese `cod_form` (el LLM no puede cambiarlo ni consultar otro formulario). Temas ajenos al formulario seleccionado, o fuera del dominio de consulta de registros, reciben un rechazo breve, sin llamar tools y sin revelar información de otros formularios. Si el usuario menciona otro formulario, se le indica cuál está activo y que lo cambie en la aplicación.
- **RF-20 Listas de selección (`TieneListaSeleccion='SI'`):** se **filtra y responde por `ValorListaSeleccion`** (normalizado, admitiendo parciales y con `TRIM`); el código de `Valor` nunca se muestra salvo petición explícita. El catálogo expone el mapa código ↔ mostrado por campo.
- **RF-21 Resolución de campos por etiqueta:** `buscar_campo` compara el texto del usuario contra `EtiquetaCampo` **y** `NombreCampo` normalizados, admite **coincidencia parcial** (ignorando palabras vacías y con `rapidfuzz` ≥ `FUZZY_THRESHOLD`), desempata con `Grupo` y pregunta si sigue ambiguo. Los campos de sistema (`Estado`, `Anulado`, `Finalizado`, fechas, usuario) se resuelven contra la cabecera. **Si no hay ninguna coincidencia de palabras**, se reintenta con el **vocabulario del formulario** («monto» → «importe», frase suelta y **sustitución en frase**) antes de recurrir al índice semántico; la red solo actúa sobre una búsqueda vacía, así que no puede adelantar a un campo que contenga la palabra del usuario. El vocabulario vive en el contexto del formulario (RF-25), **no en código** (T10.7/D83): un formulario sin contexto cargado no tiene esta red.
- **RF-22 Conteos sin duplicados:** la función puede devolver **varias filas para el mismo campo del mismo registro** (listas con dos valores para un código). Todo conteo usa `COUNT(DISTINCT CodItem)`; al leer un valor se agrupa por campo y se toma `MAX(ValorListaSeleccion)`; los listados de campos se deduplican por `NombreCampo`.
- **RF-23 Extremos con filtros:** debe poderse pedir el registro con el valor máximo/mínimo de un campo numérico aplicando filtros por valores (incluidos valores mostrados de listas) y rango de fechas, devolviendo el correlativo y el valor.
- **RF-24 Combinación de condiciones del detalle (T9.9/D73):** las preguntas que exigen **varias condiciones a la vez** sobre el mismo registro («aceptados por SUNAT **que** están afectos a detracción **y** tienen pendiente el pago de la autodetracción») se resuelven en **una sola** consulta, con hasta 3 condiciones adicionales (parámetro `filtros` de `contar_registros_por_campo` y `listar_por_campo`, y el equivalente en las tools numéricas). La **intersección la calcula SQL**; el agente no combina conteos entre sí y la respuesta enumera las condiciones aplicadas. Las condiciones adicionales comparan por **código o valor mostrado** (RF-20) y la ruta sin condiciones no cambia su comportamiento.
- **RF-25 Contexto de negocio por formulario (T10.0/D78; T10.7/D83):** cada formulario puede tener un **contexto propio** —términos y sinónimos de su jerga y reglas/asunciones de negocio— persistido en PostgreSQL y editable **sin desplegar código**. Los **términos** son datos deterministas que alimentan la resolución de campos (se prueban **después** de la coincidencia literal y **son** el vocabulario de la búsqueda: desde T10.7 no hay ningún mapa de sinónimos en código); las **reglas y asunciones** viajan como bloque de texto en el prompt del sistema, **subordinado** al bloque normativo (RF-18) y con presupuesto de tokens. El contexto es **dato del formulario, no del usuario**, y **nunca** contiene valores de registros (misma regla que la memoria, D14): es vocabulario y reglas. Solo un rol **administrador** puede escribirlo, con validación y auditoría de cambios (RF-26), y un formulario sin contexto se comporta exactamente como hoy —salvo que **no tiene red de vocabulario**: para heredar la de otro formulario existe `scripts/sembrar_contexto.py`—. La prueba de humo de T9.11 es su medida de aceptación.
- **RF-26 Rol administrador del contexto (T10.0/D78, ampliado el 2026-10-02/D82):** el contexto por formulario es un dato **compartido**: un cambio afecta a todos los usuarios que consultan ese formulario. Por eso se escribe **solo** con un rol administrador, con validación (longitud y número de entradas, sin bloques de código ni frases imperativas, sin valores de registros) y con **historial** de cambios (autor, fecha, antes/después). Un usuario sin ese rol no puede escribir contexto por ninguna vía, y el chat nunca lo muestra en crudo. El rol se toma del claim **`isAdmin`** del JWT que emite la API .NET —validado en el servidor, **nunca** del cuerpo de la petición— y, además, el usuario debe pasar la puerta del bot (`cUsaChatbot='1'`): administrar el contexto no exime de ser usuario del chatbot. El alcance del administrador es **cualquier formulario que exista** (el contexto es del formulario, no del usuario).
- **RF-3** Resolución de **formulario** por: (a) prefijo del correlativo (`CHV…`→`CHV`→ form), (b) nombre mencionado, (c) formulario por defecto de la conversación, (d) si es ambiguo, preguntar.
- **RF-4** Resolución de **campo/sección**: coincidencia exacta → normalizada (sin acentos/mayúsculas/puntuación) → difusa (`rapidfuzz`) sobre `NombreCampo`+`EtiquetaCampo`+`Grupo`. Umbral configurable; por debajo, pedir aclaración con top-3.
- **RF-5** Números: se formatean en el idioma es-PE (miles `,` decimales `.` — configurable), moneda tomada del campo `MONEDA` del registro si existe.
- **RF-6** Memoria de sesión en PostgreSQL (ver RF-11); *N* default 8 turnos.
- **RF-7** Auditoría por tool-call: usuario, tool, parámetros, nº filas, ms, tokens, error.
- **RF-8** `GET /health` (liveness) y `GET /ready` (SQL Server, PostgreSQL y Azure OpenAI alcanzables).
- **RF-9** `POST /v1/feedback`.
- **RF-10** Solo español en v1; el prompt lo fija.

## 5. Requisitos no funcionales
- **RNF-1 Exactitud:** ≥ 95 % en el golden set (`07_GOLDEN_SET.md`); 100 % en las 4 preguntas base.
- **RNF-2 Seguridad:** ver `04_SEGURIDAD.md`; cero fugas entre usuarios en tests de seguridad.
- **RNF-3 Latencia:** p95 ≤ 8 s por pregunta simple (objetivo), tool SQL ≤ 3 s (timeout 15 s).
- **RNF-4 Costos:** modelo *mini*; límites de tokens por respuesta y de turnos en memoria; rate limit por usuario (default 30 req/min).
- **RNF-5 Observabilidad:** logs JSON estructurados con `request_id`; métricas básicas.
- **RNF-6 Portabilidad:** contenedor Alpine 3.23, usuario no-root, config solo por variables de entorno.
- **RNF-7 Calidad:** `ruff`, `mypy --strict` en `app/`, cobertura ≥ 80 % en `tools/` y `catalog/`.

## 6. Decisiones de diseño clave
1. **SQL-first sin text-to-SQL libre** (seguridad + exactitud). El LLM solo elige tool y parámetros.
2. **PostgreSQL** para estado del bot; **SQL Server** solo lectura para datos de negocio.
3. **Qdrant y PostgreSQL en el `docker-compose.yml`**. Qdrant sirve la memoria de largo plazo (y catálogo semántico); PostgreSQL es la fuente de verdad. Embeddings con `OPENAI_API_KEY` (OpenAI directo), `text-embedding-3-small`, dim. 1536; solo se embeben textos de memoria/catálogo, **nunca valores de registros**.
4. Chat con **Azure OpenAI** (`gpt-5.4-mini`, ver `05_ENTORNO_DOCKER.md` sobre parámetros del modelo).

## 7. Riesgos
| ID | Riesgo | Mitigación |
|---|---|---|
| R1 | ~~`UFN_FORMITEM` ignora el usuario~~ **Resuelto en producción**. Riesgo residual: entornos no productivos con la versión antigua; usar siempre `username` del JWT | Test de seguridad contra la BD de producción/réplica con dos usuarios de distinto alcance; el bot falla cerrado si la función devuelve error |
| R2 | `msodbcsql18` sobre Alpine 3.23 | Spike T0.5; plan B FreeTDS/`pymssql` o imagen base alterna |
| R3 | Rendimiento de la TVF multi-sentencia | Medir en T1.6; caché corta por (usuario, formulario) del resultado de la TVF; pedir versión inline/índices al equipo BD. **No** usar consultas directas (saltarían la seguridad) |
| R7 | Memoria de largo plazo con datos sensibles/obsoletos | Solo hechos del usuario (no datos de registros); TTL, edición y borrado; filtro por `username` en Qdrant |
| R8 | Futuras tools (gráficos/archivos) amplían superficie de ataque | Toda tool declara permisos, límites y usa el mismo `UserContext`; artefactos con propietario y expiración |
| R4 | Alucinaciones | Solo datos de tools; validación de catálogo; temperatura/razonamiento acotados |
| R5 | Secretos en `.env` | `.env` ya está en `.gitignore`; usar Key Vault/secrets en despliegue; nunca loguear |
| R6 | Prompt injection vía valores de BD | Valores tratados como datos; JSON de tools; usuario inyectado por servidor |

## 8. Preguntas abiertas (registrar respuesta en `08_DECISIONES.md`)
- **Q1** ~~Regla de visibilidad~~ **Resuelta (D10/D12):** la aplica `UFN_FORMITEM`; `cUsaChatbot='1'` es requisito de acceso.
- **Q2** ~~¿Se corregirá `UFN_FORMITEM`?~~ **Resuelta:** ya corregida en producción. Pendiente: confirmar comportamiento (0 filas vs. error) sin acceso.
- **Q3** Alcance de formularios: *Supuesto: cualquiera al que el usuario tenga acceso; catálogo dinámico.*
- **Q4** Auth: ✅ **Resuelta (D6/D33, 2026-09-29).** Se reutiliza el JWT de FormuFácil: misma clave (`JWT_KEY` del `.env`, verificada contra un token real), mismo emisor y misma audiencia. **Ojo:** la cabecera declara el algoritmo con el nombre XML-DSig (`…xmldsig-more#hmac-sha256`) en lugar de `HS256`, por lo que la firma se valida explícitamente (`core/auth.py`). Para verificar un token a mano: `scripts.make_token --verificar "<token>"`.
- **Q5** ¿Cuota/región del deployment de chat? Desde el 2026-09-29 el vigente es `chk-formufacil-gpt-6-luna` (antes `autoextract-gpt-5.4-mini`; ver D46).
- **Q6** ¿Se desea multiformulario en una consulta (v2)?
