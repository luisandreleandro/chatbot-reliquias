# 12 – Guion del piloto (T8.2)

Este documento es para **quien coordina el piloto**, no para el bot. Dice a quién se le da el
asistente, qué se le pide, qué se mira y cuándo se decide seguir o parar.

> **Estado (2026-09-30): preparado, sin usuarios todavía.** Todo lo que dependía del software está
> hecho y verificado (ver *Preparación* al final). Lo que falta no es código: son **usuarios reales**
> usando el asistente durante unos días.

## 1. Qué es y qué no es el piloto

| | |
|---|---|
| **La demo (`client/`)** | El *vehículo*: sirve para que el equipo del front vea el widget y lo pruebe con su token. No es el piloto. |
| **El piloto** | Personas de negocio, con **sus** datos y **sus** preguntas, durante **1 o 2 semanas**. Eso es lo que da información que no tenemos. |
| **El golden set** | Mide que el bot acierta en 52 casos fijos. El piloto mide lo que **importa a los usuarios**, que no es lo que se nos ocurre preguntar. |

## 2. A quién

Hoy hay **4 usuarios** con `cUsaChatbot='1'` (comprobado con `scripts/check_alcance.py`):

| Usuario | Tipo | Formularios | Registros visibles | Para qué sirve en el piloto |
|---|---|---|---|---|
| `mleandro@hypergis.pe` | SUP | 1121, 1092 | 4 + 426 | Perfil amplio: es el que más campos tiene y el que más puede exigir al bot |
| `mochoa@agmr.ca` | TIC | 1121, 1092, 1116 | 4 + 426 + 40 | Tres formularios: prueba el cambio de contexto entre ellos |
| `RUBEN.ROJO@MACONED.COM` | COM | 1092 | **23 de 426** | Alcance restringido: el caso que más nos interesa (¿el bot respeta lo que cada uno ve?) |
| `vzuniga@hypersystemsac.com` | COM | 1127 | 9 | Otra empresa: confirma que nadie ve datos de otro |

Se empieza por **2** (uno de perfil amplio y **RUBEN.ROJO**, el restringido) y se incorpora al otro
par cuando el primero lleve dos días sin incidencias. Cuatro usuarios a la vez el primer día solo
sirve para que las incidencias se solapen.

## 3. Qué se les pide

Tres cosas, por este orden (lo primero es lo que de verdad necesitamos):

1. **Que pregunten lo que preguntan de verdad.** Las preguntas reales de su día a día ocupan el
   lugar de las que se nos ocurren. Si la respuesta no les sirve, que lo digan.
2. **Que valoren con 👍/👎** cuando la respuesta acabe (el widget lo pide bajo cada respuesta). Un 👎
   sin comentario ya vale; con comentario, diez veces más.
3. **Que avisen de una respuesta mal** (a quien coordine el piloto), no de que «el bot va raro».

Y una regla que conviene decir en voz alta: **el bot no sustituye la consulta oficial del registro**.
Lo que responda se contrasta con la pantalla de FormuFácil mientras dure el piloto.

## 4. Qué se mide

Un comando, una vez por semana (o cada vez que alguien pregunte «¿cómo va?»):

```powershell
.\tasks.ps1 informe-calidad                 # últimos 7 días
python -m poetry run python -m scripts.informe_calidad --dias 14 --json    # para comparar periodos
```

| Señal | Dónde sale | Qué se espera |
|---|---|---|
| Exactitud | Golden set (`.\tasks.ps1 test-golden`) | **≥ 95 %** (hoy 52/52, 100 %) |
| Satisfacción | Informe · *Feedback de los usuarios* | ↑ con el tiempo; los 👍 ganan a los 👎 |
| Respuestas valoradas | Informe · *Feedback de los usuarios* | Que **no** sea 0: si nadie valora, falta que se lo pidamos o el botón no se ve |
| «No lo encuentro» | Informe · *Calidad de las respuestas* | Bajo, y **con los ejemplos a mano**: cada caso es una pregunta que no sabemos resolver |
| Fugas internas | Informe · *posibles fugas* | **0**, sin excepciones |
| Latencia y coste | Informe · *Rendimiento por tool* y *Volumen y coste* | `contar_registros_estado` ~1-2 s; ~12-13 k tokens de prompt por pregunta |
| Formularios no habilitados | Logs de la API (`403 FORMULARIO_NO_HABILITADO`) | Debe ser **0**: indicaría un fallo del front |

**Umbrales para parar el piloto** (cualquiera de ellos): una fuga de datos de otro usuario o de otro
formulario; una respuesta que afirme cifras que no salen de las tools; que dos usuarios vean datos
distintos de lo que les corresponde.

## 5. Qué se hace con lo que salga

| Lo que se observe | Qué se hace |
|---|---|
| Una pregunta que no sabe resolver | Se convierte en **caso del golden set** (así no vuelve a pasar) y, si falta una capacidad, en tarea |
| Respuestas con 👎 repetidas | Se mira el `request_id` en la auditoría, se reproduce con el guion y se ajusta el prompt |
| Un campo que el usuario no encuentra | Suele ser vocabulario: entra en el catálogo semántico (se reindexa) |
| Coste alto | `docs/10_RENDIMIENTO.md` ya tiene las optimizaciones priorizadas por impacto |
| Incidencia técnica | Runbook (T8.3): `/health`, `/ready`, logs con `request_id`, y qué rotar si es una clave |

## 6. Preparación (lo que ya está hecho y verificado)

- **El `message_id` viaja en la respuesta.** `POST /v1/feedback` lo exige y hasta el 2026-09-30 no se
  devolvía: valorar era **imposible** desde el cliente (la tabla llevaba 0 filas por eso, no por
  desinterés). Ahora va en la respuesta de `/v1/chat` y en el evento `done` del SSE (**D64**).
- **El widget valora**: 👍/👎 bajo cada respuesta, con *feedback* optimista y reversión si el servidor
  lo rechaza. Verificado: el cuerpo que se envía es
  `{"conversation_id": "...", "message_id": "...", "rating": 1}`.
- **El informe lee el feedback**: sección *Feedback de los usuarios* (valoradas de total, reparto,
  satisfacción —solo con las que traen opinión, los neutros no cuentan— y comentarios con su signo).
  Sin esto, el piloto generaría valoraciones que nadie miraría.
- **El universo del piloto está comprobado** con `scripts/check_alcance.py`: 4 usuarios habilitados,
  y el restringido ve **23 de 426** registros.

## 7. Antes de empezar (lista de comprobación)

- [ ] **El backend que responde es el del código nuevo.** El contenedor sigue sirviendo la imagen
      con la que se construyó: si no se reconstruye (`docker compose up -d --build chatbot`), el
      chat puede funcionar y **no** devolver `message_id`, y entonces los botones de valoración no
      aparecen. Comprobación en un segundo: pegar el token, preguntar y mirar si sale el
      «¿Te sirvió?» debajo de la respuesta (**pasó exactamente esto el 2026-09-30**).
- [ ] **El backend alcanza el modelo.** En la máquina de desarrollo, el **contenedor no llega a
      Azure** (hay un proxy de inspección TLS en la red de Docker): el turno muere con
      `APITimeoutError` y el usuario ve que «el chat no responde» **aunque `/health` esté en
      verde**, porque `/health` no consulta dependencias. Mientras dure eso, se levanta el backend
      en el host (`docker compose stop chatbot` y `.\tasks.ps1 run`), que sí llega.
- [ ] El front del portal tiene el widget integrado **o** se entrega la URL de la demo con un token
      válido (el campo para pegar el token es de la demo, no del portal).
- [ ] `GET /ready` en verde desde la máquina de los usuarios (SQL Server, PostgreSQL, modelo y prompt).
- [ ] Un usuario recorre en 5 minutos: abrir el chat → elegir formulario → preguntar → valorar.
- [ ] Verificar que el cambio de formulario **se envía bien** (fue un fallo real: el desplegable
      mostraba uno y el bot usaba otro).
- [ ] Decidir quién lee el informe cada semana y dónde se anotan las conclusiones.
