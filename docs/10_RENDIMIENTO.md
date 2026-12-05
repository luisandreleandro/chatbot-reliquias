# 10 – Rendimiento y costos (T7.4)

> **Cómo se obtiene este informe.** Todo sale de lo que el bot ya guarda: `auditoria_tool`
> (tool, filas, `ms`, `ok`) y `mensaje` (tokens por turno). El comando es
> `python -m poetry run python -m scripts.informe_calidad --dias N` (o `.\tasks.ps1 informe-calidad`)
> y devuelve las mismas cifras en JSON con `--json`. **No se inventan números**: lo que aparece
> abajo está medido, y la fecha indica cuándo.

## 1. Medición (2026-09-30, últimos 2 días de desarrollo)

20 turnos reales (pruebas de integración, golden set y uso manual desde Postman).

| Tool | Llamadas | Errores | p50 | p95 | Máx |
|---|---|---|---|---|---|
| `buscar_campo` | 11 | 1 | **18 ms** | **6.8 s** | 7.0 s |
| `contar_registros_estado` | 9 | 0 | 1.4 s | 2.4 s | 2.8 s |
| `contar_registros_por_campo` | 7 | 0 | 915 ms | 1.2 s | 1.2 s |
| `contar_registros` | 3 | 1 | 774 ms | 904 ms | 919 ms |
| `obtener_valor_campo` | 1 | 0 | 958 ms | — | 958 ms |

| Volumen y coste | Valor |
|---|---|
| Preguntas (turnos) | 20 |
| Ejecuciones de tool | 31 (**1,55 por pregunta**) |
| Ejecuciones fallidas | 2 (6 %) |
| **Tokens de prompt** | **254.284 (~12.714 por pregunta)** |
| Tokens de completion | 1.568 |
| Respuestas que no dieron el dato | 1 (**5 %**) |
| Respuestas con posible fuga interna | **0** |

## 2. Qué dicen estas cifras

1. **El coste dominante son los tokens de prompt, no la base de datos.** ~12.700 tokens por
   pregunta: el prompt del sistema (rol + alcance + método + bloque normativo), los esquemas de
   las 15 tools y el historial. La respuesta del modelo es corta (~78 tokens), así que el gasto
   está en **volver a enviarlo todo en cada llamada**, y cada turno hace de 1 a 3 llamadas.
2. **El SQL Server remoto cuesta ~1 s por consulta** (la red domina: `SELECT 1` ≈ 400 ms y cada
   TVF añade 200-270 ms, medido en T1.6). Encaja con el p50 de 0,8-1,4 s por tool de datos. La
   mitigación ya está puesta: **una sola pasada al detalle** por consulta (pivote con `CASE WHEN …
   MAX`) y catálogo cacheado con TTL.
   **Medido al añadir las condiciones múltiples (T9.9):** la misma pregunta, en el mismo equipo y
   contra la misma base, cuesta **1,5 s** con una condición y **1,8 s** con tres
   (`contar_registros_por_campo` con dos `filtros`). El sobrecoste —300 ms, un 20 %— es el precio de
   las dos pasadas extra a la TVF: se aceptó a cambio de **no reescribir** la ruta del conteo, que
   es la que vigilan `F1`–`F5`, `C3`, `F6` y `F8`. Si algún día el conjunto crece y esos 300 ms
   importan, el camino de mejora está claro: pivote de una sola pasada (el patrón que ya usan
   `agregar_campo_numerico` y `agrupar_registros`).
3. **`buscar_campo` es rapidísimo de media y lentísimo en el peor caso**: p50 18 ms (catálogo
   tibio, en memoria) frente a p95 6,8 s. Ese p95 es el **catálogo en frío** (el primero de una
   sesión paga las funciones de SQL Server, T4.6) más el fallback semántico. Es exactamente lo que
   el precalentamiento en el arranque reduce, pero un usuario nuevo o un arranque en frío lo pagan.
   **Medido después (T9.5/D68):** parte de ese peor caso era una consulta **condenada** —«monto» no
   se parece a «Importe», la difusa devolvía vacío y el turno se iba 5–6 s al camino semántico para
   acabar en `CAMPO_NO_RECONOCIDO`—. Con la red de sinónimos de negocio, esa misma consulta cuesta
   **8,2 ms en caliente** (frente a 3,9 ms de la difusa pura) y ya no llega a tocar el índice. Ojo
   al leer estas cifras: la primera medición dio 8,5 s y **no era el cambio**, era el arranque en
   frío del catálogo (el mismo formulario responde en 4 ms después). Desde **T10.7** esa red se
   alimenta del **contexto del formulario** (PostgreSQL, en memoria del proceso) en lugar del mapa
   que vivía en código: mismo coste —las variantes se calculan con los términos ya cacheados— y una
   consulta más por formulario y TTL si el turno es el primero en pedir su contexto.
4. **El agente no se enreda**: 1,55 ejecuciones de tool por pregunta (el bucle permite hasta 8).
5. **Calidad percibida:** 5 % de respuestas que no dieron el dato y **0 respuestas con nombres
   internos, fragmentos del prompt o SQL**. La única «no lo encuentro» medida era legítima
   (faltaba el rango de fechas, arreglado en D58b).

## 3. Cómo se calcula el coste

El informe da **tokens**; el dinero depende del precio que tenga el despliegue contratado:

```
coste_por_pregunta = (tokens_prompt / 1.000)   * precio_entrada_por_1k
                   + (tokens_completion/1.000) * precio_salida_por_1k
```

Con la medición de arriba, **cada pregunta gasta ≈ 12,7k tokens de entrada y ≈ 78 de salida**.
Rellenar los precios con los de la suscripción de Azure AI Foundry y multiplicar por el volumen
esperado (preguntas/día × usuarios) da el presupuesto del piloto; el comando `--json` devuelve los
totales para hacerlo en una hoja de cálculo sin copiar a mano.

## 4. Optimizaciones propuestas (por orden de impacto)

| # | Cambio | Impacto esperado | Coste |
|---|---|---|---|
| 1 | **Recortar el prompt del sistema**: el bloque normativo y los esquemas de 15 tools viajan en cada llamada | Es la partida más grande (12,7k tokens/pregunta); mover reglas estables a un formato más compacto y ofrecer solo las tools relevantes por formulario | Medio |
| 2 | **Ajustar `HISTORY_TURNS`/`HISTORY_TOKENS_BUDGET`** midiendo con el informe (hoy 8 turnos y 6.000 tokens de presupuesto) | Directo sobre el punto 1 | Bajo |
| 3 | **Calentar el catálogo del formulario activo** al abrir una conversación (no solo de los usuarios conocidos al arrancar, T4.6) | Baja el p95 de `buscar_campo` de ~6,8 s a milisegundos para el primer turno | Bajo |
| 4 | **Cachear la resolución de campos por turno** (el mismo texto se resuelve varias veces en un turno) | Menos viajes a SQL Server en el camino caliente | Bajo |
| 5 | **Medir el catálogo de tools realmente usadas** y no ofrecer las que no aplican al formulario activo | Tokens del punto 1 y menos ruido para el modelo | Medio |

> Las propuestas **no** se implementan aquí: este documento mide y prioriza (es la tarea T7.4).
> Cada una se hará como tarea propia, con su medición antes/después, cuando el volumen del piloto
> lo justifique.

## 5. Coste del contexto por formulario (T10.3, 2026-10-02)

El bloque de reglas/asunciones del formulario (Fase 10, D78) viaja en el prompt del sistema y, como
el resto del prompt, se paga en **cada llamada** al modelo. Para que ese coste no crezca sin control
se presupuesta con `CONTEXTO_MAX_CARACTERES` (por defecto **1500**) y el bloque se recorta por
líneas completas (nunca a mitad de regla): `prompt_de_sistema` lo inserta entre el bloque normativo
y la memoria.

| Escenario | Caracteres añadidos | Tokens ≈ (caracteres/4) | Prompt ≈ |
|---|---|---|---|
| Formulario **sin** contexto cargado | 0 | 0 | ~12.700 (sin cambio) |
| Contexto dentro del presupuesto | ≤ 1500 | ≤ ~375 | ≤ ~13.075 |
| Presupuesto al tope (peor caso) | 1500 | ~375 | ~13.075 (+3 %) |

**Medido el 2026-10-03 (T10.6)** con `python -m poetry run python -m scripts.medir_contexto`: hoy el
coste del bloque es **0 tokens** en los cuatro formularios activos, y no es un error de la medición:
lo que hay cargado son **21–24 términos por formulario** (el vocabulario de T10.2/T10.7, que solo
alimenta `buscar_campo`) y **ninguna regla ni asunción** — solo las reglas y asunciones se renderizan
en el prompt. Con el presupuesto lleno (20 reglas de 100 caracteres) el bloque sale de **1393**
caracteres y añade **1578** al prompt (plantilla incluida) ≈ **395 tokens**, un **+3,1 %** sobre los
~12.700 medidos en §1: la cota del diseño se cumple y el suelo es cero.

## 6. Coste de los gráficos (T9.18, 2026-10-04)

Hay **dos** costes y conviene no confundirlos: el del **servidor** (el PNG) y el del **cliente** (la
librería que dibuja). El objeto JSON que viaja al frontend no cuesta nada apreciable: son unos pocos
cientos de bytes dentro del evento y de la respuesta.

| Qué | Medido | Nota |
|---|---|---|
| `crear_grafico` **en frío** (primera vez que el proceso renderiza) | **~2,5-2,8 s** | incluye cargar `vl-convert` y su caché de fuentes |
| `crear_grafico` **en caliente** | **~0,4 s** | medido en el widget tras varios turnos |
| Gráfico **automático** (T9.18) | **0 s de servidor** | no renderiza PNG: solo el objeto JSON; el cliente dibuja |
| Paquete del cliente | **424 kB** (120 kB de transferencia) | +56 kB de transferencia por Chart.js; con `...registerables` serían **446 kB** (medido) |

**Consecuencia práctica:** el gráfico automático es gratis (ni una iteración del modelo, ni un
render), y el caro es el PNG, que **solo** se paga cuando el usuario pide el gráfico por su nombre.
El primer render del proceso es el que se nota; después la librería está tibia. Si algún día molesta
esa latencia, la palanca está identificada: dejar de guardar el PNG (el cliente ya dibuja) y quedarse
con el objeto JSON — una llamada.


> **Cifras y método.** Los ~12.700 tokens/pregunta son los medidos en §1 (T7.4). El bloque lo produce
> `formatear_contexto`, que recorta por líneas completas: el tope real depende de cuánto midan las
> reglas del negocio, nunca supera `CONTEXTO_MAX_CARACTERES`. `scripts.medir_contexto` vuelve a medir
> cualquier día contra la base real (`--formulario 1092 --bloque` enseña el texto que viaja). La
> medición de tokens **del turno completo** con contexto cargado se hará con `scripts.informe_calidad`
> cuando el piloto tenga tráfico. Bajar el presupuesto a **0** desactiva el bloque sin tocar código
> (RF-25: un formulario sin contexto se comporta como antes de la Fase 10).
