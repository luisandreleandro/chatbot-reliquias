# 11 – Integración del front (contrato de la API)

Lo que necesita quien construye el cliente (Angular 20). **La demo funcional está en `client/`**
(widget con el icono flotante y el panel de chat) y su README explica cómo probarla y cómo llevarla
al portal.

> Este documento no es una promesa: cada endpoint, código de error y límite de aquí está tomado del
> código (`app/api/*.py`, `app/core/errors.py`, `app/config.py`) y se ha comprobado con la demo
> levantada. Si algo no coincide, el error está en este documento.

## 1. Autenticación

El front **no** usa credenciales de Azure OpenAI ni de SQL Server: esas no salen del servidor (si
estuvieran en el navegador, cualquiera las leería con el DevTools). El front solo adjunta el JWT
del usuario, el mismo que ya emite el portal:

```
Authorization: Bearer <JWT>
```

| Comprobación en el servidor | Respuesta |
|---|---|
| Firma, `exp`, `iss`, `aud` | 401 `NO_AUTENTICADO` |
| El usuario tiene `cUsaChatbot='1'` | 403 `SIN_ACCESO` |
| El `cod_form` está entre sus formularios habilitados | 403 `FORMULARIO_NO_HABILITADO` (se comprueba **antes** de llamar al modelo) |

**El usuario y sus formularios los decide el servidor** a partir del token: el front no puede
ampliar el alcance mandando `username` ni una lista de formularios (el cuerpo los rechaza).

## 2. Endpoints

| Método | Ruta | Para qué |
|---|---|---|
| `POST` | `/v1/chat` | **Hacer una pregunta** (JSON o SSE) |
| `GET` | `/v1/me` | Quién es el usuario y qué formularios puede consultar |
| `GET` | `/v1/formularios/{cod_form}/campos` | Campos del formulario (diagnóstico) |
| `GET` | `/v1/memory` · `DELETE /v1/memory` · `DELETE /v1/memory/{id}` | Ver y borrar la memoria propia |
| `GET` | `/v1/artifacts/{id}` | Descargar un artefacto propio (gráficos/archivos, Fase 9) |
| `POST` | `/v1/feedback` | Valorar una respuesta (`rating`: 1, 0, −1) |
| `GET`·`POST` | `/v1/admin/formularios/{cod_form}/contexto` | **Administración**: ver y dar de alta el contexto del formulario |
| `PATCH`·`DELETE` | `/v1/admin/contexto/{id}` | **Administración**: cambiar o dar de baja una entrada |
| `GET` | `/v1/admin/formularios/{cod_form}/contexto/historial` | **Administración**: últimos cambios del formulario |
| `GET` | `/health` | *Liveness* (público, sin token, no consulta dependencias) |
| `GET` | `/ready` | *Readiness*: SQL Server, PostgreSQL, modelo y prompt. **Requiere token**; 503 si falta algo |

### `GET /v1/me`

```json
{
  "username": "mleandro@hypergis.pe",
  "es_aprobador": false,
  "es_admin": true,
  "formularios": [{ "cod_form": 1092, "nombre": "Registro de Comprobantes", "prefijo": "COM" }]
}
```

Es la forma más cómoda de validar el token al arrancar el widget: alimenta el selector de
formulario y evita que el usuario pida algo a lo que no tiene acceso. **`es_admin`** sale del claim
`isAdmin` del JWT (lo emite la API .NET) y es lo que el front usa para mostrar u ocultar la pantalla
de administración del contexto; el backend lo vuelve a comprobar en cada llamada, así que ocultarla
no es una medida de seguridad, solo de usabilidad.

### `POST /v1/chat`

```json
{
  "cod_form": 1092,
  "message": "¿Cuántos comprobantes están rechazados?",
  "conversation_id": "44f4610b-9f9c-49f7-94bb-ca726d760e6e",
  "stream": false
}
```

| Campo | Obligatorio | Notas |
|---|---|---|
| `cod_form` | **Sí** | Todo el alcance del agente se define por formulario (RF-19) |
| `message` | **Sí** | 1 a **2000** caracteres (por encima: 422, antes de gastar tokens) |
| `conversation_id` | No | Sesión previa. Si no es del usuario, **se trata como inexistente** (sesión nueva, sin revelar nada) |
| `stream` | No | `true` → SSE (ver abajo) |

Respuesta sin `stream`:

```json
{
  "conversation_id": "44f4610b-...",
  "message_id": "9f2c1a44-...",
  "answer": "Hay 36 comprobantes en estado RECHAZADO...",
  "tool_calls": [{ "name": "contar_registros_estado", "ok": true, "error": null, "ms": 1400 }],
  "artifacts": [
    { "id": "9a1c...", "kind": "chart", "mime": "image/png", "url": "/v1/artifacts/9a1c...", "title": "NO CUMPLE por sección" }
  ],
  "charts": [
    {
      "tipo": "bar",
      "titulo": "No Cumple por sección",
      "series": [
        { "titulo": "NO CUMPLE", "data": [2, 1, 0], "etiquetas": ["COMPROMISOS SOCIALES", "MEDIO AMBIENTE", "SSO"] }
      ]
    }
  ],
  "usage": { "prompt_tokens": 12714, "completion_tokens": 78 },
  "request_id": "232735bed1364e858b903000ad608050"
}
```

Detalles que conviene tener en cuenta:

- **`answer` es la única fuente de verdad del texto.** Las cifras salen de las tools; el modelo no
  calcula. Si no hay datos, el bot lo dice (y eso no es un error).
- **`conversation_id`** se debe reenviar en las siguientes preguntas para mantener el hilo (y el
  estado de trabajo: formulario, registro y filtros vigentes).
- **`tool_calls`** sirve para enseñar «cómo lo supo»; es útil y da confianza al usuario.
- **`request_id`** coincide con el que viaja a la auditoría: es lo que hay que dar a soporte para
  investigar un caso concreto.
- **`message_id`** es el identificador del mensaje guardado con esa respuesta y **solo sirve para
  una cosa: valorarla** con `POST /v1/feedback` (que lo exige). Sin él, el cliente no tiene forma de
  decir *a qué* respuesta se refiere; por eso el widget guarda este valor, no el índice de la lista
  que pinta en pantalla.

### `stream: true` (SSE)

`Content-Type: text/event-stream`; cada evento es `data: {json}` seguido de línea en blanco.

| Evento | Cuándo | Contenido |
|---|---|---|
| `tool_start` | Al empezar una herramienta | `{name}` |
| `tool_end` | Al terminar | `{name, ok, ms, error}` |
| `artifact` | Cuando una tool genera un archivo (Fase 9) | `{id, kind, mime, url, title}` |
| `chart` | Cuando el turno tiene un gráfico que dibujar (T9.18) | `{tipo, titulo, series: [{titulo, data, etiquetas}]}` |
| `token` | Con la respuesta **troceada** | `{text}` |
| `done` | Siempre, al final | `{ok: true, conversation_id, message_id, request_id, answer, usage, tool_calls, artifacts, charts}` o `{ok: false, error, request_id}` |

⚠️ **Lo que este `stream` promete y lo que no.** Las herramientas salen **en directo** (el usuario ve
`Consultando <herramienta>…`), pero el texto llega **troceado al terminar el turno**, no palabra a
palabra: el *deployment* actual no permite `stream` del modelo con *function calling* (D52). Por eso
la interfaz debe mostrar progreso con las tools en lugar de esperar tokens que aún no existen. Si el
turno falla, llega `done` con `ok=false`: **nunca** se queda colgado esperando un evento que no va a
llegar (fue un fallo real, y tiene prueba de regresión).

### Artefactos (gráficos y archivos, Fase 9)

Cuando una tool produce un archivo aparece en **las dos** vías: el evento `artifact` durante el turno
y la lista `artifacts[]` del `done` (y del JSON sin `stream`). El `done` es la verdad final: si trae
la lista, sustituye lo acumulado con los eventos parciales (el widget hace eso).

**La descarga exige el token.** `GET /v1/artifacts/{id}` va autenticado y **solo sirve artefactos del
propio usuario** (de otro, 404 — no 403: no se revela que exista). Por eso **un `<img src>` no puede
pintar el gráfico**: no tiene forma de mandar la cabecera `Authorization`. Lo que funciona, y es lo
que hace la demo:

1. `fetch(url, { headers: { Authorization: 'Bearer <token>' } })` con el **token de la aplicación**
   (el mismo del chat, no un token nuevo).
2. `URL.createObjectURL(await respuesta.blob())` para el `<img>` y **liberarlo** (`revokeObjectURL`)
   al descartar el mensaje, o se filtran MBs en la pestaña.
3. Para descargar, un `<a download>` sobre el mismo *blob* (así el nombre del archivo lo decide el
   cliente y el token no aparece en la URL).

Un artefacto que no se puede descargar **no debería anunciarse**: si el servidor no pudo guardarlo,
la herramienta falla y el bot lo dice (D86). Es decir, ver un artefacto en la respuesta significa
que su URL funciona.

```json
{ "id": "9a1c...", "kind": "chart", "mime": "image/png", "url": "/v1/artifacts/9a1c...", "title": "NO CUMPLE por sección" }
```

`kind` es `chart` (gráficos) o `file` (descargas, T9.2); `mime` dice cómo pintarlo (`image/png`);
`title` es el título del gráfico, pensado para el *caption* y para el nombre del archivo.

### Gráficos: los dibuja el cliente (T9.18)

Cuando el turno produce un gráfico llega en el evento `chart` y, al cerrar, en `charts[]` (igual que
los artefactos: la lista final manda). El objeto es **autocontenido** —no hay que pedir nada más— y
el servidor **no manda una imagen para pintar en pantalla**: manda los datos y el cliente dibuja
(la imagen PNG del artefacto es solo para descargar).

```json
{
  "tipo": "bar",
  "titulo": "No Cumple por sección",
  "series": [{ "titulo": "NO CUMPLE", "data": [2, 1, 0], "etiquetas": ["COMPROMISOS SOCIALES", "MEDIO AMBIENTE", "SSO"] }]
}
```

- **`tipo`** ∈ `bar` · `pie` · `line` (el vocabulario del cliente; el bot habla de «barras», «torta»
  y «líneas»). Cualquier otro valor se dibuja como barras.
- **`data`** son **números** (no texto formateado): el cliente los formatea como quiera.
- **`etiquetas`** son las categorías, **una por dato** (mismo orden).
- **`series`** es una lista: varias series comparan (la leyenda aparece sola cuando hay más de una).

**Cuándo aparece sin que lo pidas:** si la respuesta es un **reparto** con dos o más categorías, el
turno lo dibuja. Son repartos un ranking, la distribución por sección y el **desglose** de un conteo
(`desglose`, `por_estado`): un reparto corto (hasta 5 categorías) se manda como `pie` y uno largo como
`bar`. Un dato suelto o un listado de registros **no** trae gráfico. Si el usuario lo pide por su
nombre, llega igual (y además con el PNG descargable), y en ese caso **reemplaza** al automático: el
cliente no verá dos gráficos del mismo dato.

**Colores:** los pone el cliente (y el servidor para el PNG) con la **misma rampa de ocho azules**
(D89, `PALETA` en `chat/grafico.ts`): en una torta, un color por categoría —más leyenda siempre
visible— y en barras/líneas, un color por serie. El modelo no elige colores.

La demo lo dibuja con **Chart.js** (`client/src/app/chat/grafico.ts`), registrando solo lo que usa:
el widget vive dentro del portal y no puede cargar media librería de gráficos (**+56 kB** de
transferencia, medido).

### `POST /v1/feedback`

```json
{ "conversation_id": "44f4610b-...", "message_id": "9f2c1a44-...", "rating": 1, "comment": "opcional" }
```

`rating`: **1** (útil), **-1** (no me sirvió) o **0** (neutro). El `message_id` y el
`conversation_id` tienen que ser **de una respuesta del propio usuario**: si no, la respuesta es 404
idéntico al de un mensaje inexistente (no se puede sondear qué conversaciones hay). Devuelve
`{ok, id, rating}`.

Es la única señal de calidad que viene del usuario y la que hace medible el piloto
(`docs/12_PILOTO.md`), así que conviene pedirla en la interfaz de forma discreta —como hace el
widget— y no esconderla en un menú.

## 3. Errores

Siempre `{"error": {"code": "...", "message": "..."}}`. El **`code` es estable**: se puede decidir
con él sin leer el mensaje (que es para enseñar o registrar). Nunca incluye trazas ni datos
internos.

| Código | HTTP | Qué hacer en el front |
|---|---|---|
| `NO_AUTENTICADO` | 401 | Renovar el token o volver al login |
| `SIN_ACCESO` | 403 | El usuario no tiene el asistente: mensaje claro, sin reintentar |
| `FORMULARIO_NO_HABILITADO` | 403 | Refrescar la lista de `/v1/me` y volver al primer formulario |
| `SIN_ROL_ADMINISTRADOR` | 403 | La pantalla de administración solo está para quien trae `is_admin: true` en `/v1/me` |
| `CONTEXTO_INVALIDO` | 400 | El contexto no cumple las reglas (RF-26); el mensaje dice **qué** rechaza: mostrarlo tal cual |
| `NO_ENCONTRADO` | 404 | Recurso inexistente **o ajeno**: no se distingue, así que no se puede sondear |
| `LIMITE_EXCEDIDO` | 429 | Esperar lo que diga `Retry-After` y reintentar |
| `CUERPO_SIN_LONGITUD` | 411 | El cuerpo tiene que declarar `Content-Length` (cualquier cliente JSON normal lo hace) |
| `CUERPO_DEMASIADO_GRANDE` | 413 | Acortar el cuerpo (≤ 64 KB) |
| `PETICION_RECHAZADA` | 400 | El proveedor bloqueó la petición por política de contenido; el bot ya responde con un rechazo cortés |
| `DEPENDENCIA_NO_DISPONIBLE` | 502 | SQL Server o el modelo no responden: ofrecer reintentar |
| — | 422 | Cuerpo inválido (Pydantic): falta un campo, mensaje vacío o de más de 2000 caracteres |

### Administración del contexto (Fase 10)

Solo para quien trae `es_admin: true` en `/v1/me` (claim `isAdmin` del JWT **y** `cUsaChatbot='1'`).
El contexto es **vocabulario y reglas del formulario**, nunca valores de registros.

```jsonc
// POST /v1/admin/formularios/1092/contexto
{ "tipo": "termino", "clave": "importe facturado", "valor": "importe",
  "campo": "IMPORTE", "prioridad": 10 }
// 201 → { "id": "…", "cod_form": 1092 }

// GET  /v1/admin/formularios/1092/contexto            → { "cod_form", "total", "entradas": […] }
// PATCH  /v1/admin/contexto/{id}                      → { "clave"?, "valor"?, "campo"?, "prioridad"?, "activo"? }
// DELETE /v1/admin/contexto/{id}                      → { "id", "cod_form" }
// GET  /v1/admin/formularios/1092/contexto/historial  → { "cod_form", "total", "cambios": [{operacion, antes, despues, username, creado_en}] }
```

`tipo` ∈ `sinonimo`, `termino` (alimentan la búsqueda de campos), `regla`, `asuncion` (van al
prompt, con presupuesto de caracteres). El formulario tiene que **existir** (`404` si no) y el
alcance del administrador es **cualquier formulario**, no solo los suyos. Un contexto que no cumple
las reglas devuelve `400 CONTEXTO_INVALIDO` con el motivo en el mensaje.

## 4. Límites y traza

| Límite | Valor por defecto | Dónde se cambia |
|---|---|---|
| Mensaje del usuario | 2000 caracteres | `MAX_CARACTERES_MENSAJE` (backend, validado también en el front) |
| Cuerpo de la petición | 64 KB | `MAX_BODY_BYTES` |
| Cuota | 30 peticiones/minuto **por usuario** (o por IP si no hay token) | `RATE_LIMIT_PER_MINUTE` |
| Filas por consulta | 200 | `MAX_ROWS` |

- `X-Request-ID`: si el cliente lo envía, se respeta (saneado y recortado a 64 caracteres); la
  respuesta lo devuelve, y el mismo identificador viaja al log y a la auditoría. Es la traza para
  pedir soporte.
- `/health` y `/ready` quedan **fuera de la cuota**: un orquestador que compruebe la salud no puede
  gastar la cuota de nadie.
- **CORS:** solo los orígenes de `CORS_ORIGINS`. En desarrollo local para la demo se evita con el
  proxy del dev server (`client/proxy.conf.json`), que no toca la configuración del backend.

## 5. La demo

`client/` es una app Angular 20 *zoneless* con **signals** y un servicio que consume este contrato
tal cual (incluido el SSE con `fetch` + `ReadableStream`, porque `HttpClient` entrega el cuerpo
entero al final y se perdería el progreso de las herramientas).

```bash
cd client && npm install && npm start     # http://localhost:4200
```

- Arranque y decisiones de diseño: **`client/README.md`**.
- Medidas del widget (verificadas a 1920, 1000 y 700 px de ancho): icono a **32 px** de la derecha y
  de abajo, **visible solo con el panel cerrado**; panel pegado 0 px abajo y a la derecha, **80 %** de
  alto y 50 % de ancho con mínimo de 780 px, y ancho completo en pantallas estrechas.
- **El formulario que se envía es el que se ve seleccionado.** El desplegable del widget se enlaza con
  `[ngModel]` + `[ngValue]`; con un `[value]` sobre opciones pintadas dinámicamente el navegador deja
  la primera opción a la vista y el chat pregunta por un formulario distinto del que el usuario cree
  tener seleccionado (pasó, y se corrigió el 2026-09-30).

## 6. Mantener el contrato al día

FastAPI ya genera el contrato en `/openapi.json` (y `/docs` en `ENV=dev`), así que la referencia
autoritativa siempre existe en ejecución. Cuando este documento y el código se separen, manda el
código: **se actualiza esto primero y luego se ajusta el cliente**, como manda el método del
proyecto.
