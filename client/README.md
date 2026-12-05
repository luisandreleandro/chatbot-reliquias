# Widget del asistente de registros (demo Angular 20)

Demo **minimalista** del cliente del asistente: un icono flotante abajo a la derecha que abre un
panel con el chat. Es lo que el equipo puede enchufar en el portal tal cual, sustituyendo el token
de prueba por el que ya emite el portal.

```
client/
  src/app/chat/
    chat.models.ts     tipos del contrato (calcados del backend)
    chat.service.ts    estado con signals + SSE real (fetch + ReadableStream)
    chat-widget.ts     componente del icono y del panel
    chat-widget.html   plantilla
    chat-widget.css    diseño: medidas, animación y responsivo
  proxy.conf.json      proxy de desarrollo hacia el backend (evita CORS)
```

El contrato completo de la API (endpoints, códigos de error, SSE, límites) está en
**`docs/11_INTEGRACION_FRONT.md`**.

## Arrancar

```bash
cd client
npm install        # la primera vez
npm start          # http://localhost:4200 (ya incluye el proxy)
```

Necesita el backend levantado en `http://127.0.0.1:8000` (`.\tasks.ps1 run`, o el contenedor con
`docker compose up -d`). El proxy de desarrollo reenvía `/v1`, `/health` y `/ready`, así que **no
hay que tocar CORS** para probar en local.

## Cómo probarlo

1. Consigue un JWT de un usuario con `cUsaChatbot='1'` (el que ya emite el portal). En desarrollo:
   `python -m poetry run python -m scripts.make_token` desde la raíz del repo.
2. Abre `http://localhost:4200`, pulsa el icono y **pega el token** en el campo que aparece.
3. Elige el formulario y pregunta. Mientras el agente trabaja verás `Consultando <herramienta>…`;
   después, la respuesta.
3b. Pide un **gráfico** («hazme un gráfico de torta del desglose del checklist CHV0000000002»): aparece
   dibujado bajo la respuesta y, si lo pidió, con un botón **Descargar** (el PNG). **Y no hace falta
   pedirlo**: si la respuesta es un reparto (un ranking, una distribución por sección, el desglose de
   un conteo con dos o más categorías), el gráfico aparece solo (T9.18).
4. **Valora la respuesta con 👍/👎**. Es lo que se mide durante el piloto
   (`docs/12_PILOTO.md`): el widget envía `POST /v1/feedback` con el `message_id` que devolvió el
   servidor.
5. Si tu usuario es **administrador** (el JWT trae el claim `isAdmin`), la cabecera muestra además
   el botón **Contexto**: abre la pantalla de administración del contexto del formulario. En
   desarrollo, el token se genera con `python -m poetry run python -m scripts.make_token --admin`.

> El token se guarda en `localStorage` **solo en la demo**, para no pegarlo en cada recarga. En el
> portal no se guarda ahí: lo adjunta el interceptor (ver abajo).

## Diseño del widget

| Elemento | Medida | Dónde |
|---|---|---|
| Icono flotante | 58×58, a **32 px** de la derecha y **32 px** de abajo. **Solo se muestra con el panel cerrado** | `--ff-distancia` en `chat-widget.css` |
| Panel | pegado **0 px** abajo y a la derecha, **80 %** de alto y **50 %** de ancho, **mínimo 780 px** | `.ff-panel` |
| Cerrar | botón en la **cabecera** (con el panel abierto no hay icono flotante: estorbaba) | `.ff-boton-icono` |
| Animación | sube desde abajo (`translateY(100%)` → `0`, 280 ms) | `.ff-panel--abierto` |

**Responsivo** (verificado a varios tamaños):

| Pantalla | Panel | Por qué |
|---|---|---|
| 1920×900 | 960×720 | 50 % del ancho y 80 % del alto, pegados abajo y a la derecha |
| 1000×900 | 780×720 | el 50 % daría 500 px: manda el mínimo de 780 px |
| 700×900 | 100 % × 80 % | en pantallas estrechas el mínimo de 780 px dejaría media pantalla fuera (media query `max-width: 820px`) |
| alto &lt; 620 px | 100 % de alto | con tan poco alto, el 80 % se queda inservible |

También respeta `prefers-reduced-motion` (sin animación) y se cierra con **Esc**.

## Administración del contexto (solo administradores)

Si el JWT trae el claim **`isAdmin`**, la cabecera del panel muestra el botón **Contexto**, que abre
`ff-contexto-admin`: listado, alta, edición, baja e historial del contexto de negocio del formulario
— reglas, asunciones, sinónimos y jerga — **sin desplegar código** (RF-25/RF-26/D82).

| Archivo | Qué es |
|---|---|
| `admin/contexto-admin.models.ts` | Tipos y límites del contrato (`app/api/admin.py`) |
| `admin/contexto-admin.service.ts` | Estado con signals + llamadas a `/v1/admin/...` |
| `admin/contexto-admin.ts` · `.html` · `.css` | La pantalla (panel propio, por encima del chat) |
| `admin/contexto-admin.service.spec.ts` | Pruebas del contrato: ruta, método, parámetros y error |

Notas de uso:

- El formulario se elige **por código**, con sugerencias de los formularios del usuario: un
  administrador puede tocar **cualquier formulario que exista**, no solo los que consulta.
- El **400** del validador se muestra tal cual: dice qué se rechaza (bloques de código, frases
  imperativas, correlativos o RUC, longitudes).
- `campo` (el ancla del término) **no se puede vaciar** al editar: hay que dar de baja la entrada y
  crearla otra vez. Es una decisión del backend, no un olvido del cliente.
- Ocultar la pantalla es **usabilidad**: el servidor vuelve a comprobar el rol en cada llamada.

Pruebas del cliente (Karma + Chrome):

```bash
cd client
npm test -- --watch=false --browsers=ChromeHeadless
```

## Cómo llevarlo al portal

1. Copia `src/app/chat/` a tu proyecto.
2. Añade el proveedor si no lo tienes: `provideHttpClient()` en `app.config.ts`.
3. Coloca el componente donde quieras el icono (por ejemplo, en el layout de la barra inferior):

   ```html
   <ff-chat-widget />
   ```

4. **Adjunta el token con un interceptor**, en lugar del campo de la demo. Si el portal ya tiene uno
   para el resto de la API, no hay que hacer nada más: el chat usa la misma cabecera
   `Authorization: Bearer …`.

   ```ts
   export const interceptorDeToken: HttpInterceptorFn = (peticion, siguiente) => {
     const token = inject(MiServicioDeSesion).token();
     return siguiente(
       token ? peticion.clone({ setHeaders: { Authorization: `Bearer ${token}` } }) : peticion,
     );
   };
   ```

   > El widget usa `fetch` (no `HttpClient`) para poder leer el SSE por partes, así que ese
   > interceptor **no** lo cubre. Es a propósito: con `HttpClient` el cuerpo llega entero al final y
   > se perdería el progreso de las herramientas. Si en tu portal el token vive en otro sitio,
   > pásalo por `ChatService.fijarToken(...)` al arrancar.

5. En producción, sirve el front y la API bajo el **mismo dominio** (lo más simple) o añade el
   origen del portal a `CORS_ORIGINS` en el backend.

## Lo que conviene saber antes de tocar el código

- **El token es del usuario, no del asistente.** Las claves de Azure OpenAI y de SQL Server no salen
  del servidor: si estuvieran en el front, cualquiera las leería con el DevTools.
- **La respuesta llega en dos tiempos.** Las herramientas se anuncian en directo (`tool_start` /
  `tool_end`), pero el texto se emite **troceado al terminar el turno**, porque el deployment actual
  no permite *streaming* del modelo con *function calling* (D52). Por eso la interfaz muestra
  «Consultando…» en lugar de esperar palabras que aún no existen. Cuando el proveedor lo permita,
  el contrato de eventos no cambia: solo cambia el cliente del LLM en el backend.
- **El alcance lo decide el servidor.** El `cod_form` que envía el widget se valida contra los
  formularios habilitados del usuario; el front solo limita la interfaz, no la seguridad.
- **El desplegable de formulario es la fuente del `cod_form` que se envía.** Usa `[ngModel]` +
  `[ngValue]`, no `[value]`: con opciones pintadas dinámicamente, un `[value]` sobre el `<select>`
  no siempre selecciona nada, el navegador deja la **primera** opción a la vista y el widget acaba
  **preguntando por un formulario distinto del que el usuario cree tener seleccionado**. Se detectó
  probando la demo, y se verifica midiendo la opción seleccionada, la cabecera **y el cuerpo
  enviado** (`cod_form`), no «se ve bien».
- **Cambiar de formulario reinicia la conversación**: el estado de trabajo del agente es por
  formulario.
- **Valorar una respuesta necesita su `message_id`**, y ese identificador lo da el servidor en la
  respuesta (el widget lo guarda en el mensaje). No vale el índice de la lista que se pinta en
  pantalla: el backend comprueba que el mensaje sea **del usuario y de la conversación** y responde
  404 si no lo es.
- **Un artefacto (un archivo) no se puede traer con `<img src="…">`.**
  `GET /v1/artifacts/{id}` va autenticado y solo entrega artefactos **del propio usuario**, así que el
  widget lo pide con `fetch` **con la cabecera `Authorization`** y se queda el `Blob`; ese mismo
  *blob* alimenta el botón de descarga. Las URL se **revocan** al reemplazar el mensaje o cerrar el
  widget (`ngOnDestroy`), porque si no la pestaña acumula MBs. Hay prueba de que la petición lleva el
  token: es justo lo que no se puede dejar «parece que funciona» (un `<img>` mostraría un cuadro
  roto y el fallo pasaría por error de red).
- **Los gráficos no son imágenes: los dibuja el cliente** (`chat/grafico.ts`, **Chart.js**). El
  servidor manda `{tipo, titulo, series:[{titulo, data, etiquetas}]}` y el componente lo traduce a la
  configuración de la librería; el tipo se decide en el servidor (`bar`/`pie`/`line`) porque quien
  conoce los datos es él. Dos detalles que costaron una corrección cada uno: en una **torta** el color
  distingue **categorías** (un color por trozo, y leyenda siempre visible) y en barras/líneas distingue
  **series**; y Chart.js se registra **selectivamente** (tres controladores y dos escalas, no
  `...registerables`) porque el widget vive dentro del portal: **424 kB** de paquete (120 kB de
  transferencia) frente a 238 kB sin gráficos y 446 kB con la librería entera.
- **La paleta es azul y no viene del modelo** (D89): `PALETA` en `chat/grafico.ts` es la **misma rampa
  de ocho azules** que usa el servidor para el PNG (`#2f4a6d` … `#cadffb`), porque los dos dibujan los
  mismos pares (categoría, valor) y un mismo dato no puede salir de dos colores. Si se cambia la
  paleta, se cambia en **los dos** sitios (el `PALETA` de `app/tools/charts/graficos.py` y el de aquí);
  la prueba unitaria del servidor exige que siga siendo una rampa de azules, sin repetidos y de oscuro
  a claro.

## Build

```bash
npm run build      # dist/client · ~425 kB (120 kB de transferencia estimada)
```
