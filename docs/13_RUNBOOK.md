# 13 – Runbook de operación (despliegue, rollback, claves, coste y alertas)

> **Qué es esto.** El procedimiento operativo del chatbot: los comandos, en orden, y **cómo se
> verifica que salió bien**. No es el diseño (ver `02_DISENO.md`) ni el entorno (ver
> `05_ENTORNO_DOCKER.md`). La prueba de si sirve es si **otra persona puede desplegar, revertir o
> rotar una clave sin llamarme**.
>
> **Regla del proyecto:** aquí no se escriben secretos. Van en `.env` (servidor) o en el gestor de
> secretos. Los valores de ejemplo son marcadores: `<dominio>`, `<token>`, `<version>`.

## 0. Entorno de producción (supuestos confirmados el 2026-09-30)

| Punto | Decisión |
|---|---|
| Servidor | **Linux** con Docker + Compose v2, despliegue **manual** (nadie automatiza por ti) |
| Aplicación | Contenedor `chatbot` (FastAPI/uvicorn) en el puerto 8000, **con Nginx + TLS delante** |
| Estado | `postgres` y `qdrant` **en el mismo servidor**, con el `docker-compose.yml` del repo |
| Datos | SQL Server **externo**, solo lectura (login `checklist_ro`); el bot nunca escribe |
| Modelo | Azure OpenAI (recurso propio) |
| Alertas | Por **correo** |

```mermaid
flowchart LR
    U[Navegador / portal Angular] -->|HTTPS| N[Nginx + TLS]
    N -->|proxy_pass 127.0.0.1:8000| B[chatbot<br/>uvicorn]
    B -->|red interna chatbot-net| P[(postgres<br/>sesiones, memoria, auditoría)]
    B -->|red interna chatbot-net| Q[(qdrant<br/>índice vectorial)]
    B -->|SELECT, solo lectura| S[(SQL Server<br/>BDCHK_FORMUFACIL)]
    B -->|salida a Internet| A[Azure OpenAI]
```

**Una réplica.** El `entrypoint` aplica migraciones al arrancar; con dos réplicas migrando a la vez
una falla (Alembic no toma bloqueo). Si algún día se escala, la primera arranca normal y el resto
con `RUN_MIGRATIONS=false`.

---

## 1. Preparación (una sola vez)

### 1.1 El archivo `.env` de producción

Vive **en el servidor**, junto al `docker-compose.yml`, con permisos `chmod 600` y **nunca** en Git.
Diferencia con desarrollo (todas las variables están en `05_ENTORNO_DOCKER.md §1`):

| Variable | En producción |
|---|---|
| `ENV` | `prod` |
| `LOG_LEVEL` | `INFO` (los logs salen en JSON) |
| `AUTH_DISABLED` | **`false`** — en dev permite saltarse el JWT; en producción nunca |
| `CORS_ORIGINS` | El dominio real del portal, no `localhost` |
| `JWT_KEY`, `JWT_ISSUER`, `JWT_AUDIENCE` | Los mismos que emite la API .NET (pedirlos, no inventarlos) |
| `POSTGRES_PASSWORD` | Propia, distinta de `chatbot` |
| `QDRANT__SERVICE__API_KEY` + `QDRANT_API_KEY` | Clave de Qdrant y la misma para el bot |
| `DATABASE_CHK_URL` | El login **de solo lectura** |
| `TOOLS_ENABLED` | `data,memory,chart` (los gráficos necesitan el grupo `chart` en la imagen) |
| `MAINTENANCE_MINUTES` | `30` (mantenimiento en segundo plano, §12); `0` lo desactiva |

> ⚠️ **Trampa conocida:** `docker compose` lee `.env` para interpolar y **su parser falla con un `$`
> literal** (`Invalid template`). Si una contraseña lleva `$`, va **URL-encoded** (`%24`).

### 1.2 Aprovisionar PostgreSQL y Qdrant

Ya está documentado y verificado en **`migrations/README.md`** (T8.5): rol y base (`00`), esquema
(`01`) o Alembic, marcado de Alembic (`02`), y las dos colecciones e índices de Qdrant
(`memoria_usuario` y `catalogo_campos`) con `migrations/qdrant/crear_colecciones.sh`.

### 1.3 El índice semántico de campos (una vez, y tras cada formulario nuevo)

```bash
# Desde el REPOSITORIO del servidor (la imagen solo lleva app/, migrations/ y el diccionario:
# los scripts de operación NO están dentro del contenedor, así que no sirve `docker compose run`).
poetry run python -m scripts.indexar_catalogo
```

> **Diagnóstico de D67:** si este índice **no** está disponible en el entorno, `buscar_campo` no se
> queda sin salida: el **vocabulario del formulario** (contexto de negocio) resuelve «monto» →
> *Importe* en milisegundos (T9.5/T10.7). Lo que no cubre nadie es una pregunta que no esté ni en el
> catálogo ni en el contexto: esa sí agota la vía semántica. Conviene comprobar el índice después de
> aprovisionar con `/ready` (checks `embeddings` y `qdrant`).

### 1.4 El contexto de negocio de cada formulario (una vez, y por cada formulario nuevo)

El **vocabulario** que hace que «monto» encuentre *Importe* y «aceptado por SUNAT» encuentre
`RESPUESTADEVALIDEZCPESUNAT` **ya no está en el código**: vive en la tabla `contexto_formulario`
(T10.7/D83). El script de esquema lo carga de serie:

```bash
psql -v ON_ERROR_STOP=1 -f sql/03_actualizar_contexto_formulario.sql   # crea las tablas y siembra
```

Es **idempotente** (`ON CONFLICT DO NOTHING`): repetirlo no duplica ni pisa lo que haya cambiado un
administrador desde el panel. Detalle completo en `migrations/README.md`.

**Señal de alarma en el arranque:** en los logs, `contexto_de_formularios_vacio` significa que
**ningún** formulario tiene contexto cargado —el vocabulario de negocio está apagado—, y
`contexto_de_formularios_cargado` (con el número de formularios) es lo esperado.

**Formulario nuevo.** Un formulario que no esté en la semilla **nace sin vocabulario**: para
heredarlo de uno que ya lo tenga, desde el repositorio del servidor:

```bash
python -m poetry run python -m scripts.sembrar_contexto --listar
python -m poetry run python -m scripts.sembrar_contexto --desde 1092 --hasta 1234
```

Copia solo el **vocabulario** (`sinonimo`, `termino`) por defecto —las reglas y asunciones hablan de
los campos de *ese* formulario—, valida cada fila y deja constancia en el historial con la firma
`carga-inicial`. Después conviene **indexar el catálogo del formulario nuevo** (§1.3) y comprobar en
el panel que el vocabulario se ve.

---

## 2. Despliegue (checklist)

Se hace **fuera del horario de uso** y avisando. Cada paso con su resultado esperado: si algo no
coincide, **para** y aplica el rollback (§4).

| # | Paso | Comando | Resultado esperado |
|---|---|---|---|
| 1 | Anotar el estado actual | `docker compose ps` y `git rev-parse --short HEAD` | Sabes qué versión estás dejando atrás |
| 2 | Copia de seguridad | §10.1 y §10.2 | Ficheros de backup con fecha, tamaño > 0 |
| 3 | Traer la versión nueva | `git fetch --tags && git checkout <tag>` | `git log -1 --oneline` muestra el commit esperado |
| 4 | Construir la imagen | `docker compose build` | Termina sin error (si falla al **descargar el driver ODBC**: es el repo 403 de Microsoft, ver `05_ENTORNO_DOCKER.md §4`) |
| 5 | Etiquetar la imagen | `docker tag formufacil-chatbot:dev formufacil-chatbot:$(date +%F)-$(git rev-parse --short HEAD)` | `docker images` lista el tag — **es lo que permite volver atrás** |
| 6 | Ver el esquema antes | `docker compose run --rm -e RUN_MIGRATIONS=false chatbot alembic current` | La revisión actual (`0002`) |
| 7 | Migrar | `docker compose run --rm -e RUN_MIGRATIONS=false chatbot alembic upgrade head` | `Running upgrade …` o nada si ya estaba al día |
| 8 | Levantar | `docker compose up -d` | `docker compose ps` → los tres servicios `running`, `postgres` y `qdrant` `healthy` |
| 9 | **Verificar** | §3 | Salud OK y **una pregunta real respondida** |
| 10 | Cerrar | — | Avisar y anotar en §11 |

**Por qué se migra en un paso aparte (§7) y no se deja al arranque:** el `entrypoint` migra solo —
y está bien como red de seguridad—, pero hacerlo explícito permite **ver la salida del `upgrade`** y
enterarte de un problema de esquema antes de que el bot empiece a atender. Si ya está en `head`,
repetirlo no hace nada (Alembic es idempotente).

---

## 3. Verificación de salud (se usa también tras rollback y rotaciones)

```bash
# 1) Liveness del contenedor (no consulta dependencias, por diseño)
curl -fsS http://127.0.0.1:8000/health
#    Esperado: {"status":"ok","env":"prod"}

# 2) Lo mismo a través de Nginx y con TLS (comprueba también el proxy y el certificado)
curl -fsS https://<dominio>/health

# 3) Nada rojo en los últimos 5 minutos
docker compose logs --since 5m chatbot | grep -iE 'error|traceback|bloque_normativo_ausente' \
  || echo "sin errores"

# 4) Un turno REAL con el token de un usuario (el token no queda en el historial)
read -rs -p "Token JWT: " TOKEN; echo
curl -sS -X POST https://<dominio>/v1/chat \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"cod_form":1092,"message":"¿Cuántos comprobantes tienen estado RECHAZADO?"}'
unset TOKEN
#    Esperado: JSON con "message_id" y una cifra que venga de una tool (hoy: 36)
```

**Qué NO sirve como verificación:**

- `/ready` — **exige token** (comprueba dependencias con la identidad del usuario), así que no es una
  sonda para un monitor. Es para diagnóstico manual, y es el sitio donde se ve si `sqlserver`,
  `postgres`, `llm`, `prompt`, `embeddings` y `qdrant` están en verde.
- Que el contenedor esté `running`. Ya nos pasó **con `/health` en verde y cada pregunta devolviendo
  500** (falta el bloque normativo del prompt) y **con el contenedor sin alcanzar Azure** (D65). Un
  contenedor arriba no es el bot funcionando: por eso el paso 4 es una pregunta real.

---

## 4. Rollback

**Cuándo revertir** (cualquiera de estos, sin pensarlo mucho):

- Errores 500 en todas las preguntas o cifras que **no** salen de las tools.
- El paso 3 o 4 de la verificación falla y no hay causa clara en 10 minutos.
- Coste desbocado (muchas más llamadas o tokens por turno que la media).

**Cómo** (≈30 segundos, sin reconstruir nada):

```bash
docker compose stop chatbot
docker tag formufacil-chatbot:<version-anterior> formufacil-chatbot:dev
docker compose up -d chatbot
# y repetir §3
```

**Qué pasa con el esquema.** Hoy las migraciones son **aditivas** (verificado: `0001` crea tablas,
`0002` añade una columna; los `DROP` viven solo en `downgrade()`), así que **la versión anterior
funciona con el esquema nuevo** y no hay que bajar el esquema para revertir el código. Si algún día
una migración deja de ser aditiva, esta frase caduca: habría que decidir entre revertir el esquema
(`alembic downgrade -1`, **con la copia de seguridad hecha**) o arreglar hacia delante.

**Qué no se deshace:** los mensajes, la auditoría y las valoraciones escritas durante la versión
nueva siguen en PostgreSQL (es lo que se quiere: son datos, no despliegue). La memoria de largo plazo
en Qdrant puede purgarse si la versión nueva guardó algo indeseado (`05_ENTORNO_DOCKER.md §8`).

---

## 5. Rotación de secretos

**Procedimiento general (dos pasos, siempre):** crear el nuevo → desplegar con el nuevo → **verificar
(§3)** → revocar el viejo. Nunca al revés: revocar primero deja una ventana de servicio caído.

| Secreto | Dónde vive | Cómo se rota | Verificación |
|---|---|---|---|
| `AZURE_OPENAI_API_KEY` | `.env` | Azure Portal → recurso → *Keys* → regenerar **key2** (deja key1 viva) → actualizar `.env` | §3 pasos 1 y 4 |
| `OPENAI_API_KEY` (embeddings) | `.env` | Portal del proveedor | `/ready` con `embeddings: true` |
| Contraseña del login RO de SQL Server | `.env` + SQL Server | `ALTER LOGIN checklist_ro WITH PASSWORD = '...'` y actualizar `.env`; el script `docs/sql/crear_usuario_chatbot_ro.sql` solo la reasigna con `-v reasignar=si` | §3 paso 4 (una consulta real) |
| `POSTGRES_PASSWORD` | `.env` | `ALTER ROLE ... PASSWORD` en el contenedor y `.env` (¡URL-encoded si lleva `$`!) | `docker compose up -d` + §3 |
| `QDRANT__SERVICE__API_KEY` / `QDRANT_API_KEY` | `.env` | Cambiar la clave del servicio y la del bot **a la vez** | `/ready` con `qdrant: true` |
| `JWT_KEY` | `.env` | **Compartido con la API .NET**: coordinar con el equipo; al rotarlo se invalidan los tokens en vuelo (los usuarios vuelven a entrar) | §3 paso 4 |

**Después de rotar cualquier clave, reinicia para que la lea:**

```bash
docker compose up -d --force-recreate chatbot
```

Y no te fíes del arranque: la comprobación es el paso 4 de §3 (un turno real).

---

## 6. Coste y límites en Azure

### 6.1 En Azure (lo que se configura una vez)

1. **Presupuesto mensual con alertas por correo** — Cost Management → *Presupuestos* → umbrales al
   **50 %, 80 % y 100 %** del importe que consideres aceptable. Es la única alerta que avisa *antes*
   de que la factura llegue.
2. **Tope de TPM/RPM del deployment** — en el recurso Azure OpenAI. Evita que un bucle agotador se
   coma la cuota del deployment (y con ella el servicio de todos).
3. *(Opcional)* Alerta de Azure Monitor sobre `429` del recurso, que es la señal de que se está
   tocando el techo de cuota.

### 6.2 En el bot (ya está, y conviene recordarlo)

| Límite | Valor | Para qué |
|---|---|---|
| `RATE_LIMIT_PER_MINUTE` | 30 | Un cliente descontrolado no multiplica el gasto |
| `MAX_TOOL_ITERATIONS` | 8 | Techo de llamadas al modelo por turno |
| `MAX_ROWS` | 200 | Una respuesta grande no infla el contexto |
| `LLM_TIMEOUT_SECONDS` / `MAX_RETRIES` | 60 / 3 | Un timeout no se convierte en reintentos infinitos |
| `HISTORY_TOKENS_BUDGET` | 6000 | El historial no crece sin freno |
| `MAX_CARACTERES_MENSAJE` | 2000 | Tope del mensaje del usuario |

### 6.3 Cómo se mide (y dónde está el gasto)

```bash
# Desde el repositorio y con el .env del servidor (PostgreSQL está expuesto en 127.0.0.1:5432).
# Si el repo no está en el servidor: túnel SSH desde tu equipo → ssh -L 5432:127.0.0.1:5432 <servidor>
poetry run python -m scripts.informe_calidad
```

Dice los **tokens de prompt y de completion por turno**, las ejecuciones de tool por pregunta y las
respuestas sin dato. Lo medido (T7.4): **~12.700 tokens de prompt por pregunta**; el gasto está en
**reenviar el prompt del sistema y los esquemas de las tools** en cada llamada, no en SQL Server.
Cualquier recorte del prompt se nota **linealmente** en la factura (`10_RENDIMIENTO.md` tiene las
optimizaciones priorizadas).

**Deuda conocida que cuesta dinero:** no hay tope de **llamadas iguales por turno**. En un caso real
(la pregunta de agrupación de D66) el bot hizo **39 llamadas en un solo turno** intentando contar a
mano. La regla del prompt lo desaconseja, pero nada lo impide; es la acción (3) de D66.

---

## 7. Alertas y vigilancia

Sin Prometheus ni Grafana (D60): lo que se mira es el log y un chequeo periódico.
**En este despliegue no hay monitor externo** (confirmado por el equipo el 2026-09-30), así que la
vía acordada es el **cron del propio servidor (§7.2)**, que necesita un MTA instalado para que `mail`
funcione. La opción §7.1 queda como mejora barata si algún día se quiere que avise alguien de fuera.

### 7.1 Disponibilidad por correo (recomendado: monitor externo)

Un servicio de *uptime* que haga `GET https://<dominio>/health` **cada 5 minutos** desde fuera y
avise por correo si falla 2 veces seguidas. Ventaja frente a un cron local: si el servidor entero se
cae, el que avisa es otro.

### 7.2 Si prefieres que el aviso salga del propio servidor

```bash
# /etc/cron.d/chatbot-salud   (requiere un MTA configurado para `mail`)
*/5 * * * * root curl -fsS -m 10 https://<dominio>/health >/dev/null \
            || echo "chatbot /health KO en $(hostname) $(date)" | mail -s "ALERTA chatbot" <tu-correo>
# 0 7 * * *      errores de las últimas 24 h
0 7 * * * root docker compose -f /srv/chatbot/docker-compose.yml logs --since 24h chatbot \
            | grep -ciE '"level":"(error|critical)"' | grep -qv '^0$' \
            && echo "hay errores en el log del chatbot" | mail -s "ALERTA chatbot (log)" <tu-correo>
```

### 7.3 Rutina semanal (5 minutos, y es la que de verdad informa)

| Qué | Dónde | Señal de alarma |
|---|---|---|
| Fugas de datos o de instrucciones | `informe_calidad` (§6.3) | **cualquier** fuga: umbral de parada del piloto |
| Respuestas «no lo encuentro» | idem | por encima del 10 % |
| Satisfacción (👍/👎) | idem, sección de feedback | caída sostenida |
| Errores de tool | idem | por encima del 5 % |
| Disco y backups | `df -h`, §10 | menos de 20 % libre |

---

## 8. Nginx + TLS

### 8.1 El puerto del contenedor (ya endurecido en el repo)

El `docker-compose.yml` **publica el bot solo en loopback** (cambio aplicado el 2026-09-30). Antes
estaba en `8000:8000`, es decir en **todas** las interfaces: si el cortafuegos no lo bloqueaba, se
llegaba al bot **sin TLS y saltándose Nginx**. La forma correcta, que es la que está en el repo:

```yaml
    ports:
      - "127.0.0.1:8000:8000"   # solo accesible desde el propio servidor (Nginx)
```

**Al actualizar el `docker-compose.yml` en el servidor, comprueba que esta línea sigue así** —es de
las cosas que se pierden al copiar un compose de otro sitio—. `postgres` (5432) y `qdrant`
(6333/6334) ya están en loopback; no los toques.

### 8.2 Bloque de Nginx

```nginx
server {
    listen 443 ssl;
    server_name <dominio>;
    ssl_certificate     /etc/letsencrypt/live/<dominio>/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/<dominio>/privkey.pem;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Host              $host;
        proxy_set_header X-Real-IP         $remote_addr;
        proxy_set_header X-Forwarded-For   $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;

        # SSE del chat: SIN esto el chat parece colgado (los tokens se quedan en el buffer
        # del proxy y solo se ven al terminar el turno). El agente puede tardar: sube el timeout.
        proxy_buffering off;
        proxy_cache off;
        proxy_read_timeout 300s;
        proxy_send_timeout 300s;
        proxy_set_header X-Accel-Buffering no;

        client_max_body_size 64k;   # alineado con MAX_BODY_BYTES
    }
}
server { listen 80; server_name <dominio>; return 301 https://$host$request_uri; }
```

**`CORS_ORIGINS`** tiene que incluir el origen real del portal (`https://<dominio-del-portal>`), o el
navegador bloqueará la petición antes de que llegue al bot.

---

## 9. Incidentes: síntoma → qué mirar → qué hacer

| Síntoma | Diagnóstico | Acción |
|---|---|---|
| El chat no responde pero `/health` dice OK | El contenedor no alcanza Azure (clave caducada, cuota agotada, salida bloqueada) — ya pasó (D65) | `docker compose logs chatbot \| grep -iE 'APITimeoutError\|401\|429'`; probar la salida a Internet **desde el contenedor**; si es la clave, rotarla (§5) |
| **Todas** las preguntas dan 500 | Falta el bloque normativo del prompt (la imagen no copió `docs/09_DICCIONARIO_DATOS.md`) | Buscar `bloque_normativo_ausente` en el log; reconstruir la imagen (es un fallo de build, no de configuración) |
| Responde, pero con datos de otro formulario o cifras raras | Esquema desactualizado o caché del catálogo | `alembic current` vs `alembic heads`; `docker compose up -d --force-recreate chatbot` |
| «No puedo responder» de forma repetida | Dependencia caída (`/ready` lo dice con token) o el índice del catálogo vacío | Revisar `postgres`/`qdrant` `healthy`; reindexar el catálogo (§1.3) |
| Coste por las nubes | Turnos con muchísimas llamadas a tools | `informe_calidad` (tokens y ejecuciones por turno); bajar `MAX_TOOL_ITERATIONS`, revisar `10_RENDIMIENTO.md` |
| La memoria no recuerda nada | Qdrant caído: el bot sigue respondiendo **sin** memoria y sin avisar | `/ready` con `qdrant`; revisar el contenedor; **es un fallo silencioso**, no lo dejes pasar |
| Respuestas lentas sin error | Azure saturado o el catálogo en frío (primer turno tras arrancar) | Mirar la latencia p95 en `informe_calidad`; considerar promoción del deployment |
| Un turno falla con `turno_sse_fallido` | El log ya trae el **tipo**, el **mensaje acotado** (`detalle`, 200 caracteres) y el `request_id` del turno (T9.10) | Buscar ese `request_id` en `auditoria_tool` para ver las tools que sí llegaron a correr; si el detalle apunta a un `ImportError`/`NameError`, es código a medio desplegar o una edición en caliente — **reconstruir la imagen** y reiniciar, no parchear el contenedor |
| Se perdió información | — | Restaurar según §10.3 |

> **Lección medida (2026-09-30):** un fallo de turno que solo registra el nombre de la excepción deja el incidente sin diagnóstico. Lo que se busca en un incidente es la frase que explica qué se rompió (por ejemplo, el nombre del import que falta), no la clase de la excepción. Con `detalle` acotado a 200 caracteres se diagnostica sin volcar la respuesta del proveedor ni datos de la petición; por el mismo camino de siempre, los secretos que aparezcan en el texto se tapan.

---

## 10. Copias de seguridad

### 10.1 PostgreSQL (lo imprescindible: sesiones, memoria, auditoría, feedback)

```bash
mkdir -p /srv/backups/postgres
docker compose exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
  | gzip > /srv/backups/postgres/chatbot_$(date +%F_%H%M).sql.gz
ls -lh /srv/backups/postgres | tail -3      # comprobar que el fichero NO está vacío
```

### 10.2 Qdrant (índices vectoriales; son reconstruibles, pero ahorran tiempo)

```bash
curl -fsS -X POST -H "api-key: $QDRANT_API_KEY" \
  http://127.0.0.1:6333/collections/memoria_usuario/snapshots
curl -fsS -X POST -H "api-key: $QDRANT_API_KEY" \
  http://127.0.0.1:6333/collections/catalogo_campos/snapshots
# La respuesta trae el nombre del snapshot; se descarga con
#   curl -fsS -H "api-key: $QDRANT_API_KEY" -o memoria.snapshot \
#     http://127.0.0.1:6333/collections/memoria_usuario/snapshots/<nombre>
```

### 10.3 Restaurar (y **probar que restaura**)

```bash
gunzip -c /srv/backups/postgres/chatbot_2026-09-30_0300.sql.gz \
  | docker compose exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
```

**Retención sugerida:** 7 diarias + 4 semanales + 1 mensual, fuera del servidor (una copia en el
mismo disco no protege de un fallo de disco). Y una **prueba de restauración trimestral** en una base
de ensayo: una copia que nunca se restaura no es una copia, es una esperanza.

---

## 11. Registro de despliegues

Se anota aquí (o en `docs/06_TAREAS.md`, sección *Registro de avance*) para poder relacionar «algo
empezó a ir mal» con «qué se desplegó ese día».

| Fecha | Versión / tag | Qué cambió | Verificación §3 | Notas |
|---|---|---|---|---|
| | | | | |

---

## 12. Mantenimiento en segundo plano

Dos tareas corren **dentro del contenedor**, cada `MAINTENANCE_MINUTES` (30 por defecto), en segundo
plano y sin tocar el camino de una petición (T8.6):

1. **Cerrar las sesiones inactivas** (más de `SESSION_IDLE_MINUTES` sin actividad): antes de
   cerrarlas se guarda el **resumen** y se extraen las preferencias del usuario hacia la memoria de
   largo plazo. Sin esta tarea, la memoria automática **no ocurre** (solo funcionaría `recordar`).
2. **Purgar los artefactos caducados** (`ARTIFACT_TTL_HOURS`): borra el archivo del volumen **y** su
   fila. El gráfico ya no se servía al caducar, pero el archivo se quedaba: son datos de negocio
   (el desglose de un checklist, el ranking de proveedores) y la retención tiene que cumplirse.

**Qué mirar en el log:**

```bash
docker compose logs --since 24h chatbot | grep -E "mantenimiento|sesiones_cerradas|artefactos_purgados"
```

| Línea | Significa |
|---|---|
| `mantenimiento_hecho` (sesiones/entradas/artefactos) | Trabajo real del periodo |
| `mantenimiento_memoria_fallido` / `mantenimiento_artefactos_fallido` | Falló esa tarea **y solo esa** (son independientes); el bot sigue atendiendo |
| `artefactos_sin_borrar` (con rutas) | No se pudo borrar el archivo (permisos). Se reintenta en la siguiente pasada; si se repite, mirar el volumen |
| `mantenimiento_desactivado` | `MAINTENANCE_MINUTES=0` |

**Para que pase ahora** (sin esperar al intervalo), desde el **repositorio** del servidor:

```bash
poetry run python -m scripts.purgar_artefactos          # --json para automatizar
```

> ⚠️ El script borra **los archivos que ve ese proceso**: `ARTIFACTS_DIR` es un volumen del
> contenedor (`/data/artifacts`). Servido en Docker, lo normal es dejar que lo haga el mantenimiento
> automático (que sí está dentro) y usar el script para comprobar que la limpieza funciona.

---

## Anexo A – Chuleta

```bash
cd /srv/chatbot                       # donde vive el compose

docker compose ps                     # estado de los tres servicios
docker compose logs -f --tail=100 chatbot
curl -fsS http://127.0.0.1:8000/health || echo "NO SALUDABLE"

# desplegar
git fetch --tags && git checkout <tag> && docker compose build \
  && docker tag formufacil-chatbot:dev formufacil-chatbot:$(date +%F)-$(git rev-parse --short HEAD) \
  && docker compose run --rm -e RUN_MIGRATIONS=false chatbot alembic upgrade head \
  && docker compose up -d

# revertir
docker compose stop chatbot && docker tag formufacil-chatbot:<version> formufacil-chatbot:dev \
  && docker compose up -d chatbot

# medir (desde el repositorio; los scripts no van dentro de la imagen)
poetry run python -m scripts.informe_calidad
```
