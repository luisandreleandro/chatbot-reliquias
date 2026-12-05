# `migrations/` – esquema de PostgreSQL y colecciones de Qdrant

Este directorio contiene **todo lo necesario para preparar el entorno de producción** del
chatbot: la base de datos PostgreSQL, su esquema y las colecciones de Qdrant.

```
migrations/
  versions/         migraciones de Alembic (0001, 0002) – la vía normal del proyecto
  env.py            configuración de Alembic (lee el DSN de PG_DSN)
  sql/              los mismos objetos en SQL puro, para un despliegue sin Python
    00_base_de_datos_y_rol.sql
    01_esquema.sql
    02_marcar_esquema_en_alembic.sql
    03_actualizar_contexto_formulario.sql   actualiza una base que YA existe (Fase 10)
  qdrant/
    crear_colecciones.sh   colecciones e índices de Qdrant (no son imprescindibles: ver abajo)
```

> **Nada de esto guarda datos de negocio.** PostgreSQL guarda el estado del bot (conversaciones,
> mensajes, memoria, auditoría, artefactos y feedback). Los registros de formularios viven en
> **SQL Server**, que se consulta en solo lectura y no se aprovisiona aquí.

---

## Camino A (el normal): Alembic

Es el que usa el proyecto y el que aplica el propio contenedor al arrancar
(`docker/entrypoint.sh` con `RUN_MIGRATIONS=true`). No hay que hacer nada a mano:

```bash
alembic upgrade head                     # crea o pone al día el esquema
alembic check                            # verifica que no hay deriva con el modelo
```

En Windows/PowerShell del repositorio: `.\tasks.ps1 db-upgrade` y `.\tasks.ps1 db-check`.

## Camino B: SQL puro (despliegue sin Python)

Para un entorno donde no se quiera ejecutar Python para desplegar (o donde lo haga el equipo de
base de datos con `psql`), los tres ficheros de `sql/` producen **el mismo esquema**, en este
orden:

```bash
# 1) rol de la aplicación + base de datos (conectado a la base de mantenimiento `postgres`)
psql -h <host> -U postgres -d postgres -f sql/00_base_de_datos_y_rol.sql

# 2) esquema: 8 tablas, índices y la extensión pg_trgm (conectado a la base nueva)
psql -h <host> -U <rol> -d <db> -f sql/01_esquema.sql

# 3) solo si se va a arrancar el bot con RUN_MIGRATIONS=true
psql -h <host> -U <rol> -d <db> -f sql/02_marcar_esquema_en_alembic.sql
```

Detalles que conviene saber antes de ejecutarlos:

| Detalle | Por qué |
|---|---|
| `00` es **conservador** con la contraseña | Si el rol ya existe **no la cambia**. Volver a ejecutarlo en producción no puede dejar a la aplicación sin poder conectar. Para cambiarla hay que pedirlo: `-v reasignar=si`. Si no se pasa `-v clave=...`, la pide por consola (no queda en ningún fichero ni en el historial). |
| El rol queda como **dueño** de la base | Desde PostgreSQL 15 el esquema `public` pertenece al dueño de la base, así que el rol crea las tablas sin `GRANT` adicionales (comprobado con un rol sin privilegios de superusuario sobre PostgreSQL 17). |
| `01` es **idempotente**, pero **no evoluciona** | Se puede repetir sin error (`IF NOT EXISTS`). Lo que **no** hace es modificar tablas ya existentes: para cambios de esquema se usa Alembic, que es lo que sabe hacerlo sin perder datos. |
| `02` evita un fallo real | Si el esquema se creó con SQL puro y luego arranca el contenedor con `RUN_MIGRATIONS=true`, Alembic intentaría aplicar `0001` y fallaría con `relation "conversacion" already exists`. Este fichero deja `alembic_version` en `0003`, que es la última revisión **y la que corresponde a lo que crea `01_esquema.sql`**. Si se creó con Alembic, **no** hay que ejecutarlo. |
| La extensión `pg_trgm` | La necesita el índice GIN de `memoria_usuario.texto` (respaldo de la búsqueda vectorial). Es una extensión *trusted*: la puede crear el dueño de la base. |

### Camino C: actualizar una base que **ya existe**

`01_esquema.sql` **no evoluciona** el esquema: sirve para crear una base nueva (y es idempotente,
pero no corrige tablas ya creadas). Para poner al día una base de producción que estaba en la
revisión `0002` —sin el contexto de negocio por formulario— hay un cuarto fichero, que hace
**exactamente** lo mismo que `alembic upgrade 0003`:

```bash
psql -v ON_ERROR_STOP=1 -f sql/03_actualizar_contexto_formulario.sql
```

Crea `contexto_formulario` y `contexto_formulario_historial` con sus índices (`IF NOT EXISTS`: si ya
existen, no hace nada) y deja `alembic_version` en `0003` para que el arranque del contenedor
(`RUN_MIGRATIONS=true`) no intente crearlas otra vez. **No borra ni modifica datos.**

Además **carga el contenido inicial de contexto**: los 21 sinónimos que vivían en
`app/catalog/sinonimos.py` (para los formularios activos `1092`, `1116`, `1121` y `1127`, tal como
estaban en el código) y la **semilla medida** en T9.11 («concepto» → `DESCRIPCIN` en el `1092`,
«aceptado por SUNAT» → `RESPUESTADEVALIDEZCPESUNAT`, «importe facturado» → `IMPORTE` en el
`1116`/`1127`, …). Es idempotente (`ON CONFLICT ... DO NOTHING`, no duplica ni pisa un valor que haya
cambiado un administrador) y **no escribe historial**: la carga inicial no la hizo una persona desde
el panel. Las **reglas y asunciones** no se siembran, porque no hay ninguna medida: las escribe el
negocio.

> **El mapa de código ya no existe (T10.7/D83).** `app/catalog/sinonimos.py` se retiró: desde
> entonces esta semilla es el **único** vocabulario de negocio, y por eso es tan importante cargarla.
>
> **Formularios nuevos.** El vocabulario es **por formulario**, así que un formulario que no esté en
> la semilla **nace sin vocabulario** (en él, «monto» no encuentra nada). Para heredarlo de uno que
> ya lo tenga:
>
> ```bash
> python -m poetry run python -m scripts.sembrar_contexto --listar
> python -m poetry run python -m scripts.sembrar_contexto --desde 1092 --hasta 1234
> ```
>
> El script copia solo el vocabulario (`sinonimo`, `termino`) por defecto —las reglas hablan de los
> campos de *ese* formulario—, valida cada fila y deja constancia en el historial. Repetirlo no
> duplica (`--sobrescribir` iguala lo que ya existía).

> En un aprovisionamiento **nuevo** con SQL puro, ejecute `01_esquema.sql` y después este `03`
> (es seguro: solo añade lo que falte, incluida la semilla).

> Si el despliegue lo hace el contenedor con `RUN_MIGRATIONS=true`, **no** hace falta este fichero:
> `alembic upgrade head` crea las tablas y marca la versión. Y recuerde que esto actualiza la
> **base de datos**: el código nuevo (bloque `CONTEXTO` del prompt y API de administración) se
> despliega con la imagen, en el mismo despliegue.

### Qué crea `01_esquema.sql`

| Tabla | Para qué |
|---|---|
| `conversacion` | Sesión de chat de un usuario sobre un formulario, con su estado de trabajo (JSON) |
| `mensaje` | Los turnos; `secuencia` es la columna de orden (dentro de una transacción `now()` devuelve la hora de inicio, así que `creado_en` **no** ordena) |
| `memoria_usuario` | Memoria de largo plazo: preferencias, alias, hechos y resúmenes. Nunca valores de registros |
| `artefacto` | Metadatos de gráficos/archivos (Fase 9); el contenido va a `ARTIFACTS_DIR` |
| `auditoria_tool` | Cada ejecución de tool: parámetros, filas, milisegundos y error |
| `feedback` | Valoración de una respuesta concreta |
| `contexto_formulario` | Contexto de negocio **de un formulario**: vocabulario (`sinonimo`, `termino`) y reglas/asunciones. Dato compartido: lo escribe un administrador (Fase 10) |
| `contexto_formulario_historial` | Quién cambió qué y cuándo, con antes/después. Sin clave foránea a propósito: es auditoría y sobrevive al borrado |
| `alembic_version` | Solo la crea `02` (Alembic la crea por su cuenta) |

---

## Qdrant: ¿hace falta preparar algo?

**No es obligatorio.** El bot crea cada colección la primera vez que la necesita
(`app/vector/qdrant.asegurar_coleccion`) y `indexar-catalogo` crea la del catálogo. Pero
aprovisionarlas de antemano tiene dos ventajas: el primer turno de un usuario no paga la creación,
y se pueden crear los **índices de payload**, que **el código no crea** y que aceleran los filtros
(por usuario en la memoria, por formulario en el catálogo):

```bash
QDRANT_URL=http://127.0.0.1:6333 ./qdrant/crear_colecciones.sh
# con API key:  QDRANT_URL=https://qdrant.interno:6333 QDRANT_API_KEY=<secreto> ./qdrant/crear_colecciones.sh
# otro tamaño:  DIMENSION=1536 (por defecto; DEBE coincidir con EMBEDDINGS_VECTOR_SIZE)
```

| Colección | Contenido | Filtro obligatorio |
|---|---|---|
| `memoria_usuario` | Embeddings de la memoria de largo plazo (la verdad está en PostgreSQL) | `username` |
| `catalogo_campos` | Embeddings del catálogo semántico de campos | `cod_form` (los formularios habilitados del usuario) |

El script es **seguro de repetir**: si la colección existe, no la toca, pero **comprueba su
dimensión** y falla con un mensaje claro si no coincide. Esto no es un detalle teórico: Qdrant no
admite vectores de otro tamaño y un desajuste hace que **todas** las indexaciones y búsquedas
devuelvan 400, con el índice vectorial inservible y sin ningún síntoma visible (ya pasó una vez:
la colección del entorno de desarrollo se creó con dimensión 8 desde una prueba y la memoria
nunca llegó a indexarse).

Después de crear la colección del catálogo hay que llenarla:

```bash
.\tasks.ps1 indexar-catalogo        # o: python -m poetry run python -m scripts.indexar_catalogo
```

---

## Cómo se verificó esto

No es una transcripción del DDL «a mano»; se comprobó contra los servicios reales:

1. El SQL de `01_esquema.sql` se escribió a partir del DDL que Alembic genera
   (`alembic upgrade head --sql`), que es exactamente lo que produce la app.
2. Se aplicó a una base **vacía** con un rol **sin privilegios de superusuario** sobre
   PostgreSQL 17: las 8 tablas, los 11 índices y la extensión se crearon sin un solo `GRANT`.
3. Se aplicó **dos veces** seguidas para comprobar que es idempotente (solo avisos
   `already exists, skipping`).
4. `alembic check` contra esa base creada solo con SQL: **«No new upgrade operations detected»**,
   es decir, el esquema del SQL y el del modelo ORM son el mismo (sin deriva).
5. En `00`, se comparó el hash de la contraseña de un rol existente antes y después de reejecutar
   el script: **no cambia**; y con `-v reasignar=si`, cambia.
6. `qdrant/crear_colecciones.sh` se ejecutó contra un Qdrant real: crea las colecciones desde
   cero, detecta las existentes con la dimensión correcta y **falla con código 1** si encuentra
   una colección con otra dimensión.
