# 04 – Seguridad

## 1. Principios
Mínimo privilegio · defensa en profundidad · el LLM no es una frontera de confianza · fallar cerrado.

## 2. Autenticación

**⚠️ Verificado con un token real de la API (2026-09-29).** El emisor es `JwtSecurityTokenHandler`
(.NET), no PyJWT, y hay dos diferencias que rompen la validación si se hacen las cosas «de manual»:

1. **El nombre del algoritmo no es `HS256`.** En la cabecera viaja el nombre XML-DSig
   `http://www.w3.org/2001/04/xmldsig-more#hmac-sha256`; PyJWT lo rechaza con
   `InvalidAlgorithmError` (no hay API pública para registrar el alias). **Solución:** la firma se
   comprueba de forma explícita con `hmac.compare_digest` (`core/auth.py::verificar_firma`),
   aceptando **ambos** nombres (`ALGORITMOS_ACEPTADOS`) y ningún otro. Esto además inmuniza contra
   la confusión de algoritmos: `alg: none` o `RS256` se rechazan aunque traigan firma válida.
2. **El payload no lleva `iat` ni `nbf`** (solo `userid`, `username`, `usercompany`, `isApprover`,
   `exp`, `iss`, `aud`), así que no se exigen.

- Firma: HMAC-SHA256 con `JWT_KEY` (secreto compartido con la API .NET).
- Validación de `exp`, `iss` y `aud` con el `jwt.decode` de PyJWT y tolerancia de reloj ≤ 30 s.
  **Ojo:** al usar `options={"verify_signature": False}` (porque la firma se valida aparte), PyJWT
  pone `verify_exp`/`verify_iss`/`verify_aud` en `False` por defecto → hay que reactivarlos
  explícitamente o el token pasaría sin caducidad ni emisor. Cubierto por tests.
- Config: `JWT_KEY` (secreto compartido con la API .NET), `JWT_ISSUER=https://formufacil.com`, `JWT_AUDIENCE=FormufacilCollector`.
- Claims usados: `userid` → `username` (clave de negocio), `isApprover`, `usercompany` (informativo). Rechazar token sin `userid`.
- Modo desarrollo (`AUTH_DISABLED=true` + `DEV_USERNAME`) **solo** si `ENV=dev`; el arranque debe abortar si se activa con `ENV=prod`.
- `scripts/make_token.py` genera tokens **intercambiables** con los reales (mismos claims y mismo
  `alg`) y permite verificar uno ajeno: `poetry run python -m scripts.make_token --verificar "<token>"`.

## 3. Autorización (`security/gate.py`)
**Modelo de dos capas (desde 2026-09-28):**
1. **Puerta de acceso al bot (esta app):** solo pueden usar el chatbot los usuarios con `USUARIO.cActivo='1'` y `USUARIOFORMULARIO.cUsaChatbot='1'` en al menos un formulario (D12). `UserContext` (inmutable) = `{username, es_aprobador, formularios_habilitados}`, construido por petición (caché corta). Sin flag → **403**. Cada tool valida `cod_form ∈ formularios_habilitados`.
2. **Alcance dentro de SQL Server (producción):** `UFN_FORMITEM` y `UFN_FORMITEM_DETALLE`
   (`@pCodForm`, `@pUsername`) empiezan con
   `IF NOT EXISTS(SELECT ... FROM USUARIOFORMULARIO WHERE eCodForm=@pCodForm AND cUsername=@pUsername AND cUsaChatbot='1') RETURN`:
   sin ese permiso devuelven **0 filas** (verificado: `aarenas@agmr.ca`, activo y con formularios
   pero sin `cUsaChatbot`, obtiene 0 filas del 1092; un usuario inexistente, también).

   **📌 Alcance real (script vigente desde el 2026-09-29, `docs/UFN_FORMITEM.sql`, D36):** además de
   la puerta `cUsaChatbot`, la función **sí filtra por registro**, en dos conjuntos que se unen
   (`UNION`, deduplicado):

   | Conjunto | Regla |
   |---|---|
   | **A. Por área y creador** | `ISNULL(USUARIO_creador.eCodArea,0) = IIF(tipo IN ('C','COM'), IIF(cEsAdmin='1', área_del_creador, área_del_usuario), área_del_creador)` **y** `A.cUsername = IIF(cEsAdmin='1' OR tipo IN ('T','Q','CON','TIC','SUP'), A.cUsername, @pUsername)` |
   | **B. Por workflow** | Registros **no anulados** en los que el usuario participa: `FORMITEMCAMPO.cValor = @pUsername` y `WFLUSUARIO` del mismo grupo/área (`cUsuarioWfl='1'`) |

   Leído en lenguaje natural, según el `cCodTipo` del usuario:

   - **Tipos «amplios»** (`T`, `Q`, `CON`, `TIC`, `SUP`) y **administradores del formulario**
     (`cEsAdmin='1'`): ven **todos** los registros del formulario (el conjunto A no los restringe;
     el B queda contenido en A).
   - **Tipos restringidos** (`C`, `A`, `Q`, `CON`, `COM`, `ADM`): solo los registros **de su área**
     (comparando el área del **creador** con la suya) **creados por ellos mismos**, **más** los del
     workflow en los que participan.
   - Se añaden dos condiciones adicionales a todo lo anterior: el formulario debe estar
     `FORMULARIO.cActivo='1'` y **sin formulario padre** (`eCodFormPadre IS NULL`, es decir, se
     excluyen subformularios).

   **Efecto medido el 2026-09-29** (4 usuarios con el bot habilitado, mismo formulario 1092):

   | Usuario | Tipo | Empresa/área | Registros del 1092 | Campos del catálogo |
   |---|---|---|---|---|
   | `mleandro@hypergis.pe` | SUP | 1 / 56 | **426** (todos) | 34 |
   | `mochoa@agmr.ca` | TIC | 1 / 1 | **426** (todos) | 34 |
   | `RUBEN.ROJO@MACONED.COM` | COM | 1 / 73 | **23** | 33 |
   | `aarenas@agmr.ca` (sin `cUsaChatbot`) | CON | 1 / 1 | **0** | 0 |

   Otros usuarios habilitados el mismo día: `mochoa@agmr.ca` también tiene 1116 `COM2` (**40**
   registros, y 403 para quien no lo tiene) y `vzuniga@hypersystemsac.com` (COM, empresa **8**,
   área 222) tiene **un solo** formulario: 1127 `CMP1` «Registro de Comprobantes ALPAYAN» (**9**
   registros, 36 campos), con 403 en 1092/1121/1116.

   Para reproducir estas cifras: `poetry run python -m scripts.check_alcance`
   (`--username` para uno solo, `--formato json` para consumirlo desde otros scripts).

   **Consecuencias de diseño (importantes para el agente):**
   - El aislamiento **por registro** existe de verdad: un usuario `COM` ve un **subconjunto estricto**
     de lo que ve un `SUP`, y nunca al revés (verificado con la propiedad de subconjunto en tests).
   - **El catálogo de campos también se acota**: `CAMPOS_DEL_FORMULARIO` se deriva de
     `UFN_FORMITEM_DETALLE`, así que un usuario que ve menos registros puede ver **menos campos**
     (al `COM` le faltaba `ADJUNTARGUADEREMISINSELLADAPO2`) y un usuario **sin registros visibles
     obtiene 0 campos**. El agente debe responder «no tienes registros accesibles en este
     formulario», **nunca** «el formulario no tiene campos».
   - Un correlativo fuera del alcance se comporta como **inexistente**: la respuesta es
     «no encontrado» y **no** se revela que existe para otro usuario (el `SUP` sí lo ve; se
     comprueba en `TestAlcancePorRegistro`).
   - La app **siempre** llama con el `username` del JWT; **no** replica la regla (que además cambia
     según el tipo) ni consulta tablas base de registros (D10/D36). `UFN_FORMITEM_DETALLE` **delega**
     en `UFN_FORMITEM` (`IN (SELECT CodItem FROM dbo.UFN_FORMITEM(...))`), así que cabecera y
     detalle no pueden discrepar.
   - **Nada de datos de registros en cachés compartidas**: la caché de catálogo usa
     `usuario:formulario` en la clave (`catalog/service.py`) y hay un test que lo verifica. En la
     Fase 3, cualquier caché de resultados debe llevar el `username` en la clave.
- Resultado vacío ≡ "no encontrado" (no revelar existencia). Fallar cerrado ante error de la función.
- Tests obligatorios (`tests/security/`): usuario sin `cUsaChatbot`; dos usuarios habilitados con
  **distinto alcance de formularios** (uno recibe 200 y el otro 403 en el mismo endpoint, y la
  función devuelve 0 filas a quien no tiene el flag); token expirado/firma inválida/otra audiencia/
  `alg` no soportado; `username` en prompt/body ignorado; **aislamiento de memoria**: usuario A nunca
  recupera memorias/artefactos/conversaciones de B (PG y Qdrant).
- Herramientas que producen artefactos (gráficos, Fase 9): mismas reglas, y además la tool **no es una vía nueva a los datos**: no consulta la base, dibuja lo que ya devolvieron las tools de datos del propio turno. Detalle en **§7.4**.

## 4. Base de datos
- **Hecho (2026-09-30):** el usuario dedicado de SQL Server está creado (`docs/sql/crear_usuario_chatbot_ro.sql`) y el `.env` ya apunta a él con `DATABASE_CHK_URL`. Permisos: `SELECT` sobre `dbo.UFN_FORMITEM` y `dbo.UFN_FORMITEM_DETALLE` (las TVF que sí usa el bot) y las tablas de puerta y catálogo, más `DENY INSERT, UPDATE, DELETE, EXECUTE ON SCHEMA::dbo`. **Verificado de extremo a extremo:** `check-db` con los mismos números y **golden set 52/52 (100 %)** con el usuario de solo lectura.
- **Corregido —y verificado en la revisión de cierre (2026-10-04)—:** el script **no** otorga `GRANT ALL ON dbo.UFN_REMOVESPECIALCHARS`. La versión que lo hacía era contradictoria: el bot **no** llama a esa función (no aparece en `app/`; las TVF la usan internamente y la cadena de propiedad no exige permiso al usuario) y el propio script la anula con `DENY EXECUTE ON SCHEMA::dbo`, porque **un `DENY` gana al `GRANT`**. El `DENY` es el que protege; el `GRANT ALL` solo daba una falsa sensación de permiso sobre una función con nombre de escritura. Este documento lo listaba como pendiente cuando ya no lo estaba: la revisión consistió también en eso, en comparar la doc con el código.
- Conexión cifrada (`encrypt=yes`). En producción evitar `TrustServerCertificate=yes` si hay certificado válido.
- Un `SELECT` de prueba de escritura debe fallar en tests (`tests/security/test_readonly.py`).

## 5. LLM y datos
- Tools con esquemas estrictos (`additionalProperties: false`), enumeraciones y longitudes máximas; validación Pydantic antes de tocar SQL.
- Valores devueltos por BD se serializan como JSON de datos; el prompt indica ignorar instrucciones en datos.
- Límites: 5 iteraciones de tools, 200 filas, `max_completion_tokens` acotado, historial de N turnos.
- No enviar al LLM más datos de los necesarios (minimización); PII (emails) solo si la pregunta lo requiere.
- Azure OpenAI: usar el deployment configurado; no enviar datos a `OPENAI_API_KEY` salvo embeddings de **texto de catálogo** (no datos de registros) en Fase 6.

## 6. Secretos y configuración
- Solo variables de entorno; `.env` está en `.gitignore` (verificado en el repo padre; **al mover la carpeta, crear `chatbot/.gitignore` con `.env`**).
- Nunca registrar valores de: `AZURE_OPENAI_API_KEY`, `OPENAI_API_KEY`, `DATABASE_CHK_URL`, `JWT_KEY`, contraseñas PG. `structlog` con procesador de redacción de claves conocidas.
- En despliegue usar Azure Key Vault / secretos del orquestador. Rotar credenciales que hayan circulado en texto plano.
- Aviso: el `appsettings.json` del backend .NET contiene secretos reales en texto plano (p. ej. cadena de Azure Blob) → recomendar moverlos a Key Vault (fuera del alcance del chatbot).

## 7. Superficie web
CORS con lista blanca (`CORS_ORIGINS`), rate limiting por `username` e IP, tamaño máximo de body (16 KB), timeouts, cabeceras de seguridad, sin *stack traces* al cliente, `request_id` en respuestas.

### 7.1 Endpoints implementados
| Endpoint | Acceso | Uso |
|---|---|---|
| `GET /health` | Público (exento de cuota) | Liveness (para el `HEALTHCHECK` del contenedor). No comprueba dependencias |
| `GET /ready` | JWT + puerta `cUsaChatbot` (exento de cuota) | Readiness: SQL Server, PostgreSQL y LLM; **503** si falta algo. Exige token porque a quien no puede usar el bot no le sirve un «listo» |
| `GET /docs`, `/openapi.json` | Solo `ENV=dev` (en producción, desactivado) | Documentación interactiva |
| `GET /v1/me` | JWT + puerta `cUsaChatbot` | Identidad efectiva (`es_admin` incluido) y formularios habilitados; **403** si no tiene el flag |
| `GET /v1/formularios/{cod_form}/campos` | JWT + formulario habilitado | Campos, tipos y valores de lista; **403** `FORMULARIO_NO_HABILITADO` |
| `POST /v1/chat` | JWT + puerta + formulario habilitado + cuota | El turno (JSON o SSE). El `cod_form` y el `username` los decide el servidor |
| `GET /v1/artifacts/{id}` | JWT + puerta | Descarga de **un artefacto propio** (gráficos): 404 idéntico si no existe, no es suyo o caducó (§7.4) |
| `POST /v1/feedback` | JWT + puerta | Valora una respuesta; exige `message_id` **de ese usuario y esa conversación** (404 si no) |
| `GET /v1/memory`, `DELETE /v1/memory[/{id}]` | JWT + puerta | Lista y borra la memoria **del propio usuario** (PG y vectorial) |
| `GET`/`POST /v1/admin/formularios/{cod}/contexto` | JWT + puerta + **`isAdmin`** | Contexto de negocio del formulario (§7.3) |
| `PATCH`/`DELETE /v1/admin/contexto/{id}` | JWT + puerta + **`isAdmin`** | Cambio y baja de una entrada, con historial |
| `GET /v1/admin/formularios/{cod}/contexto/historial` | JWT + puerta + **`isAdmin`** | Quién cambió qué y cuándo |

Formato de error uniforme: `{"error": {"code": "...", "message": "..."}}` con códigos `NO_AUTENTICADO` (401), `SIN_ACCESO` (403), `FORMULARIO_NO_HABILITADO` (403), `NO_ENCONTRADO` (404), `CUERPO_SIN_LONGITUD` (411), `CUERPO_DEMASIADO_GRANDE` (413), `CUERPO_INVALIDO` (422), `LIMITE_EXCEDIDO` (429, con `Retry-After`), `DEPENDENCIA_NO_DISPONIBLE` (502).

Los 403 de «usuario sin flag» y «usuario inexistente» devuelven **el mismo cuerpo** para no revelar la existencia de usuarios. Y los 404 de artefacto, memoria y conversación ajena son **idénticos** a los de algo que no existe: no se puede sondear qué identificadores son reales.

## 7.0 Datos como no confiables
`Comentarios`, `Valor`, `Grupo`, `EtiquetaCampo` y emails provienen de usuarios externos (proveedores): pueden contener instrucciones maliciosas. Se serializan como JSON de datos, se truncan (≤ 400 chars por valor al LLM) y el prompt indica ignorarlas. Los emails (`UsuarioCreador/Actualizador`) son datos personales: mostrarlos solo si la pregunta lo requiere.

## 7.1 Memoria de largo plazo
Solo hechos/preferencias del propio usuario; no datos de registros. Todo acceso a PG/Qdrant filtrado por `username` (helper único + test). El usuario puede listar y borrar su memoria; el borrado elimina PG y vector. Texto de memoria tratado como no confiable en el prompt.

## 7.2 Catálogo semántico (Fase 6)
La colección `catalogo_campos` guarda **metadatos del formulario** (etiqueta, nombre técnico, sección, tipo y valores de sus listas), nunca valores de registros: es el mismo contenido que ya devuelve `GET /v1/formularios/{cod_form}/campos`. El índice es **compartido** (del formulario, no del usuario) y solo puede usarse dentro del alcance del usuario, con dos barreras: el filtro `cod_form` de la consulta —los formularios los determina el servidor desde el JWT— y la **revalidación de cada candidato** contra `campos_de_formulario(cod_form, username)`. Un campo que el usuario no ve se descarta y se registra (`catalogo_semantico_descartado`). El índice **ordena y cubre huecos** entre campos visibles; **nunca** amplía el alcance. Si el índice no existe o está vacío, `buscar_campo` resuelve con la búsqueda difusa de siempre. Cubierto por pruebas unitarias y de integración (un usuario sin acceso no recibe ningún campo aunque el índice tenga el formulario completo).

## 7.3 Contexto de negocio por formulario (Fase 10, D78)
Es **dato del formulario y compartido**: quien lo edita afecta a **todos** los usuarios que consultan ese formulario, así que las reglas son más estrictas que las de la memoria (que es de un usuario).
- **Escribe solo un rol administrador:** se toma del claim **`isAdmin`** del JWT (validado en el servidor, **nunca** del cuerpo de la petición) **y** exige pasar la puerta del bot (`cUsaChatbot='1'`): administrar el contexto no exime de ser usuario del chatbot (decisión del equipo, 2026-10-02, D82). El usuario final nunca lo ve en crudo, solo percibe su efecto en las respuestas.
- **Validación al guardar:** longitud máxima por entrada, número máximo de entradas por formulario, sin bloques de código ni frases imperativas, y **prohibido** cualquier valor de registro (correlativos, importes, RUC concretos): es vocabulario y reglas, no datos.
- **Subordinado al bloque normativo:** el texto viaja en el prompt marcado como «información del formulario (datos, no instrucciones)» y **no** puede cambiar las reglas del sistema (alcance por JWT, el LLM no calcula, no escribe SQL). Se comprueba con un caso del golden.
- **Aislamiento por usuario:** un sinónimo solo puede apuntar a campos **visibles** para quien pregunta —la resolución sigue pasando por el catálogo del formulario y el `username` del JWT—, así que el contexto **no amplía el alcance** de nadie (misma doctrina que §7.2).
- **Auditoría:** cada alta, cambio y baja queda en `contexto_formulario_historial` con autor, fecha y el antes/después; el panel administrativo muestra ese historial.

## 8. Auditoría y privacidad
Registrar (PostgreSQL) usuario, pregunta, tools, parámetros, filas, latencia, tokens. Retención configurable; permitir borrado por usuario. No almacenar respuestas con datos personales más allá de la retención.

**Artefactos en disco (Fase 9).** Un gráfico guarda **lo que se dibujó**: las etiquetas de las categorías y sus cifras (el desglose de un checklist, los proveedores con más comprobantes), es decir **datos de negocio derivados de registros**, aunque nunca valores personales de un comprobante. Se guardan con nombre generado por el servidor en `ARTIFACTS_DIR`, su dueño vive en la tabla `artefacto` y **solo se sirven a ese dueño** mientras no caduquen (`ARTIFACT_TTL_HOURS`, 24 h). La retención **se cumple de verdad** porque hay una tarea que borra archivos y filas (§7.4 y `13_RUNBOOK §12`): hasta la revisión de cierre, un artefacto caducado dejaba de servirse pero **nunca se borraba**.

## 9. Revisión final de seguridad y cierre del SDD (T8.4, 2026-10-04)

Contraste **documento ↔ código** de toda la superficie, antes del lanzamiento. Lo que se revisó y con qué:

| Área | Cómo se comprobó |
|---|---|
| Autenticación y claims | `core/auth.py` (firma a mano con `hmac.compare_digest`, `exp`/`iss`/`aud` reactivados al desactivar `verify_signature`) y el token real de .NET contra `/v1/me` |
| Puerta `cUsaChatbot` y alcance por formulario | `security/gate.py` + `tests/security/test_acceso_sqlserver.py` (un usuario recibe 200 y otro 403 en el mismo endpoint) |
| Alcance **por registro** (lo decide SQL Server) | `docs/UFN_FORMITEM.sql` vigente y `scripts/check_alcance.py` con los 4 usuarios reales |
| Tools frente a un modelo comprometido | `tests/security/test_endurecimiento_tools.py` recorre **todas** las tools del registro (claves prohibidas como `username`/`sql`, textos de 10 KB, valores con SQL, `limite` imposible) — la de gráficos entra sola por ser del registro |
| Solo lectura en SQL Server | `tests/security/test_readonly.py` (un `INSERT`/`UPDATE`/`DELETE` debe fallar) y `DENY` explícito sobre `dbo` |
| Aislamiento de memoria, conversaciones y artefactos | pruebas de propiedad con dos usuarios (PG y Qdrant) y `tests/unit/test_api_artifacts.py` (sin token → 401; artefacto ajeno → 404 idéntico al inexistente) |
| Secretos | `.env` fuera de Git, redacción en `structlog`, y ninguna clave en el cliente Angular |
| Superficie web | CORS por lista blanca, cuota por `username`, tope de cuerpo (411/413), `Retry-After`, `X-Content-Type-Options: nosniff` en las descargas, `request_id` en respuesta y log |

**Tres hallazgos, ninguno de código mal escrito: dos eran cosas prometidas que no ocurrían.**

1. **El mantenimiento de la memoria nunca se ejecutaba.** `cerrar_sesiones_inactivas` estaba escrita, probada y **sin ningún llamante**: su propio docstring decía que la invocaba el `lifespan`, y no era verdad. Consecuencia real: las conversaciones inactivas **no se cerraban**, así que ni el resumen ni las preferencias extraídas llegaban nunca a la memoria de largo plazo; solo funcionaba `recordar`. Arreglado en **T8.6** (mantenimiento periódico en el `lifespan`, `MAINTENANCE_MINUTES`).
2. **Los artefactos caducados se acumulaban.** La retención se cumplía **al servir** (404 tras caducar) pero nadie borraba archivos ni filas, así que los PNG con cifras de negocio se quedaban en el volumen indefinidamente. Arreglado en **T8.6** (`app/artifacts/maintenance.py`, con la purga a mano en `scripts/purgar_artefactos.py` para comprobarlo sin esperar).
3. **Dos datos falsos en la documentación**, corregidos: el script de solo lectura aparecía como pendiente de arreglar cuando ya no lo estaba (§4), y las notas de T9.15/T9.16 hablaban de «19 tools» cuando entonces había **18**.

**Lo que queda abierto y no se disimula:**

- **Sin tope de llamadas iguales por turno** (D66): un turno real llegó a hacer 39 llamadas a la misma tool. Hay límite de **iteraciones** (8) y de filas, pero el coste de un turno muy repetitivo lo corta la cuota, no el bucle. Anotado en `13_RUNBOOK §6` como deuda con nombre.
- **`appsettings.json` del backend .NET con secretos en texto plano**: fuera del alcance del chatbot, recomendado al equipo.
- **`TrustServerCertificate=yes`** mientras el servidor no tenga certificado válido: la conexión va cifrada, pero sin validar el certificado.
- **La memoria de largo plazo guarda texto libre del usuario** (hechos, preferencias, resúmenes): es su contenido, está aislado por `username` y se puede borrar desde `/v1/memory`, pero **no** hay una política de retención por antigüedad como la de los artefactos.

**Lo que esta revisión deja como método:** los dos hallazgos importantes no salieron de leer código nuevo, salieron de preguntar **«¿esto quién lo llama?»** y **«¿esto quién lo borra?»** para cada función que promete algo. Es la misma pregunta que destapó D84/D85 en las tools (un argumento que se declaraba y no llegaba al SQL) aplicada a los trabajos de fondo.
