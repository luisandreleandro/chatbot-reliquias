# 03 – Datos y SQL permitido

Todas las consultas usan **parámetros enlazados** (`:nombre` en SQLAlchemy `text()`), nunca concatenación. Normalización de comparaciones: `Valor`/`Grupo` con collation de la BD (habitualmente CI/AS); para acentos usar `COLLATE Latin1_General_CI_AI` al comparar secciones/valores de texto.

## 1. Conexión
- Variable `DATABASE_CHK_URL` (formato SQLAlchemy, ya funcional): `mssql+pyodbc://<user>:<pwd>@<host>:1433/BDCHK_FORMUFACIL?driver=ODBC+Driver+18+for+SQL+Server&encrypt=yes&TrustServerCertificate=yes`.
- Pool pequeño (`pool_size=5`), `pool_pre_ping=True`, `timeout` de consulta 15 s, `isolation_level="READ UNCOMMITTED"` o `SNAPSHOT` si se autoriza (lectura de reporting), modo solo lectura por permisos.
- Contraseñas con caracteres especiales deben ir *URL-encoded* en la URL.
- En Windows dev: Driver 18 instalado. En Alpine: `msodbcsql18` (spike T0.5).

## 2. Fuentes: `UFN_FORMITEM` (cabecera) y `UFN_FORMITEM_DETALLE` (atributos)
> Significado de columnas, tipos y reglas de respuesta: **`09_DICCIONARIO_DATOS.md`** (leerlo antes de escribir cualquier tool).
>
> **Seguridad:** toda lectura pasa por estas dos funciones con el `username` del JWT (nunca del LLM/body); la visibilidad la aplican las funciones (D10). Sin filas → "no encontrado". `UFN_FORMITEM_DETALLE` además devuelve vacío si el usuario no tiene `cUsaChatbot='1'` en el formulario.

### 2.1 Cabecera – `dbo.UFN_FORMITEM(:cod_form, :username)` (1 fila por registro)
Columnas: `CodItem, Correlativo, Formulario, FechaRegistro, UsuarioCreador, UsuarioActualizador, Estado, Comentarios, Anulado, Finalizado, CodArea, CodEmpresa`.
```sql
-- Conteo de registros con filtros de estado (US-12). Filtros opcionales vía (:p IS NULL OR col = :p)
SELECT COUNT(*) AS total,
       SUM(CASE WHEN Anulado='SI' THEN 1 ELSE 0 END)    AS anulados,
       SUM(CASE WHEN Finalizado='SI' THEN 1 ELSE 0 END) AS finalizados
FROM dbo.UFN_FORMITEM(:cod_form, :username)
WHERE (:estado IS NULL OR Estado = :estado)
  AND (:anulado IS NULL OR Anulado = :anulado)
  AND (:finalizado IS NULL OR Finalizado = :finalizado)
  AND (:creador IS NULL OR UsuarioCreador = :creador)
  AND (:desde IS NULL OR FechaRegistro >= :desde)
  AND (:hasta IS NULL OR FechaRegistro < DATEADD(DAY,1,:hasta));

-- Estado de un registro (US-13)
SELECT Correlativo, Estado, Anulado, Finalizado, FechaRegistro, UsuarioCreador, UsuarioActualizador, Comentarios
FROM dbo.UFN_FORMITEM(:cod_form, :username) WHERE Correlativo = :correlativo;

-- Listado acotado (TOP :max_rows) ordenado por fecha desc
SELECT TOP (:max_rows) Correlativo, Estado, Anulado, Finalizado, FechaRegistro
FROM dbo.UFN_FORMITEM(:cod_form, :username) WHERE ... ORDER BY FechaRegistro DESC;

-- Distribución por estado
SELECT Estado, COUNT(*) AS n FROM dbo.UFN_FORMITEM(:cod_form, :username) GROUP BY Estado;
```
`Anulado`/`Finalizado` son `'SI'`/`'NO'`; normalizar la entrada del usuario antes de enlazarla (`09 §4`). `Comentarios` puede ser `NULL`, vacío o el literal `'NULL'` → normalizar a "sin comentarios".

### 2.2 Detalle – `dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)` (1 fila por campo)
Columnas: `CodItem, Correlativo, FechaRegistro, CodCampo, NombreCampo, EtiquetaCampo, TipoDato, Posicion, Valor, Grupo, OrdenGrupo, OrdenItem`.

**Combinar cabecera y detalle** (p. ej. "monto de los registros no anulados"): filtrar primero en cabecera por `CodItem` y unir: `... FROM UFN_FORMITEM_DETALLE(...) d JOIN UFN_FORMITEM(...) h ON h.CodItem = d.CodItem WHERE h.Anulado='NO' AND d.NombreCampo=:campo`. Ambas funciones son costosas (TVF multi-sentencia): materializar una vez por turno (caché §3) en vez de llamarlas repetidamente.

```sql
-- Valor de un campo por correlativo (US-1)
SELECT Correlativo, NombreCampo, EtiquetaCampo, TipoDato, Valor
FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
WHERE Correlativo = :correlativo AND NombreCampo = :campo;

-- Conteo de registros por valor de campo (US-2)
SELECT COUNT(DISTINCT CodItem) AS n
FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
WHERE NombreCampo = :campo AND Valor = :valor;   -- la seguridad la aplica la función

-- Conteo checklist por resultado, opcional sección (US-3, US-4)
SELECT COUNT(*) AS n
FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
WHERE TipoDato = 'CHECKLIST' AND Posicion = 'CUERPO'
  AND Correlativo = :correlativo AND Valor = :resultado
  AND (:seccion IS NULL OR Grupo COLLATE Latin1_General_CI_AI = :seccion COLLATE Latin1_General_CI_AI);

-- Reparto del checklist **por sección** (US-11, T9.17): la sección de un ítem es su `Grupo`
SELECT Grupo AS seccion, Valor, COUNT(*) AS n
FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
WHERE TipoDato = 'CHECKLIST'
  AND (:correlativo IS NULL OR Correlativo = :correlativo)
GROUP BY Grupo, Valor
ORDER BY Grupo, Valor;   -- una sola consulta donde antes hacía falta conocer las secciones y pedirlas una a una

-- Agregación numérica
SELECT SUM(TRY_CAST(Valor AS DECIMAL(18,4))) AS v, COUNT(TRY_CAST(Valor AS DECIMAL(18,4))) AS n
FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
WHERE NombreCampo = :campo AND TipoDato = 'NUMERIC';   -- solo NUMERIC; otros tipos se rechazan antes de llegar aquí
```

**Agregación filtrada (`AGREGACION_FILTRADA`, D43).** Cuando la agregación lleva condiciones sobre otros campos («suma del monto bruto de la contratista 20513338881»), se **pivota por registro** y se agrega después: así una lista duplicada no infla la suma (§2.3 regla 1). Hasta 3 filtros, con `NULL` en los huecos para que el SQL siga siendo estático:

```sql
-- Suma (o AVG/MIN/MAX/COUNT) por registro, con hasta 3 condiciones por valor mostrado
WITH cab AS (
    SELECT CodItem FROM dbo.UFN_FORMITEM(:cod_form, :username)
    WHERE (:desde IS NULL OR FechaRegistro >= :desde)
      AND (:hasta IS NULL OR FechaRegistro < DATEADD(DAY, 1, :hasta))
), det AS (
    SELECT CodItem, NombreCampo, Valor, LTRIM(RTRIM(ValorListaSeleccion)) AS mostrado
    FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
), piv AS (
    SELECT CodItem,
           MAX(CASE WHEN NombreCampo = :campo    THEN TRY_CAST(Valor AS DECIMAL(18,4)) END) AS v,
           MAX(CASE WHEN NombreCampo = :f1_campo THEN mostrado END) AS f1_mostrado,
           MAX(CASE WHEN NombreCampo = :f1_campo THEN Valor END)    AS f1_codigo
    FROM det GROUP BY CodItem
)
SELECT SUM(p.v) AS suma, AVG(p.v) AS promedio, MIN(p.v) AS minimo, MAX(p.v) AS maximo,
       COUNT(p.v) AS n
FROM piv p JOIN cab ON cab.CodItem = p.CodItem
WHERE (:f1_campo IS NULL OR p.f1_codigo = :f1_valor
       OR p.f1_mostrado COLLATE Latin1_General_CI_AI = :f1_valor COLLATE Latin1_General_CI_AI);
       -- … y hasta :f3_campo/:f3_valor
```
Notas: **no se observaron decimales con coma** en los datos reales (T1.4: `2580`, `12.00`, `0.0`), así que basta `TRY_CAST(Valor AS DECIMAL(18,4))`; mantener el `REPLACE` solo como defensa si aparece. `TRY_CAST` descarta los vacíos (`n` no cuenta los `NULL`), que es el comportamiento correcto ("sin dato" ≠ 0).

### 2.3 Listas de selección y duplicados (RF-20, RF-22)
Cuando `TieneListaSeleccion = 'SI'`, `Valor` es el **código** y `ValorListaSeleccion` el **valor mostrado** (`09_DICCIONARIO_DATOS.md §3.2`).

```sql
-- Conteo filtrando por el valor que ve el usuario (no por el código)
SELECT COUNT(DISTINCT CodItem) AS n
FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
WHERE NombreCampo = :campo
  AND (Valor = :valor_o_codigo
       OR TRIM(ValorListaSeleccion) COLLATE Latin1_General_CI_AI = :valor_o_codigo COLLATE Latin1_General_CI_AI);

-- Contenido del registro con valores mostrados y sin filas duplicadas
WITH det AS (
    SELECT CodItem, NombreCampo, EtiquetaCampo, TipoDato,
           Valor, TRIM(ValorListaSeleccion) AS mostrado
    FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
    WHERE Correlativo = :correlativo
)
SELECT NombreCampo, EtiquetaCampo, TipoDato,
       MAX(Valor)     AS codigo,      -- un solo valor por campo
       MAX(mostrado)  AS mostrado
FROM det
GROUP BY CodItem, NombreCampo, EtiquetaCampo, TipoDato
ORDER BY NombreCampo;

-- Extremo numérico con filtros por valores mostrados (una pasada al detalle)
WITH det AS (
    SELECT CodItem, Correlativo, NombreCampo, Valor, TRIM(ValorListaSeleccion) AS mostrado
    FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
), piv AS (
    SELECT CodItem, MAX(Correlativo) AS correlativo,
           MAX(CASE WHEN NombreCampo = :campo_filtro   THEN mostrado END) AS filtro,
           MAX(CASE WHEN NombreCampo = :campo_agregado THEN Valor END)    AS valor
    FROM det GROUP BY CodItem
)
SELECT TOP (:limite) correlativo,
       TRY_CAST(valor AS DECIMAL(18,4)) AS valor
FROM piv
WHERE filtro COLLATE Latin1_General_CI_AI = :valor_filtro COLLATE Latin1_General_CI_AI
ORDER BY TRY_CAST(valor AS DECIMAL(18,4)) DESC;
```

**Reglas obligatorias:**
1. **Nunca** contar filas del detalle: usar `COUNT(DISTINCT CodItem)` — el `LEFT JOIN` a la lista puede repetir la fila del registro (caso real: 574 filas / 425 registros).
2. Al leer un campo, agrupar por `CodItem` y tomar `MAX(...)`: `MAX` sobre `ValorListaSeleccion` descarta la variante vacía (verificado).
3. `TRIM` siempre: los valores mostrados traen espacios sobrantes (`'XPLORA GROUP '`).

## 3. Rendimiento (R3) – sin "modo directo"
~~Consultas directas a tablas base~~ **prohibidas**: saltarían la seguridad de la función. **Medición real (T1.6, 2026-09-29)** con `poetry run python -m scripts.bench_sql` (8 iteraciones, servidor remoto):

| Consulta | p50 | p95 |
|---|---|---|
| `SELECT 1` (ida y vuelta a la red) | **399 ms** | 402 ms |
| `SELECT COUNT(*) FROM dbo.FORMCAMPO` (tabla base) | 401 ms | 403 ms |
| `UFN_FORMITEM` (cabecera 1092: 426 registros) | 592 ms | 690 ms |
| `UFN_FORMITEM_DETALLE` (detalle 1092) | 670 ms | 870 ms |
| `UFN_FORMITEM_DETALLE` (detalle 1121: 3 registros) | 642 ms | 754 ms |
| detalle filtrado por **un solo** correlativo | 649 ms | — |
| catálogo con caché TTL | ~0-6 ms | ~8 ms |
| `buscar_campo` **frío** (8 viajes: campos + listas) | 5 321 ms | — |

**Conclusiones:**
1. El coste lo domina la **latencia de red** (~400 ms por viaje), no las funciones: cada TVF añade solo ~200-270 ms sobre un `SELECT 1`.
2. **Filtrar por correlativo no ahorra tiempo**: la TVF materializa todo el formulario. No sirve como optimización.
3. Regla de diseño: **minimizar el número de viajes por turno**. Las consultas que combinan cabecera y detalle se resuelven con **una sola pasada** (pivote `CASE WHEN ... MAX(...)`), como en `EXTREMO_NUMERICO`.
4. La **caché del catálogo es imprescindible**: 5 321 ms → 6 ms. Conviene **precalentarla en el arranque** (T4.6).
5. Si el bot se despliega en la misma red/región que SQL Server, el coste fijo baja drásticamente sin cambiar código.

## 4. Autorización (solo puerta de acceso al bot)
La visibilidad de registros la resuelve `UFN_FORMITEM`. La aplicación solo consulta qué formularios tiene habilitados el usuario para el bot (`cUsaChatbot='1'`) y valida que el usuario esté activo:

```sql
SELECT UF.eCodForm FROM dbo.USUARIOFORMULARIO UF
JOIN dbo.USUARIO U ON U.cUsername = UF.cUsername AND U.cActivo = '1'
JOIN dbo.FORMULARIO F ON F.eCodForm = UF.eCodForm AND F.cActivo = '1'
WHERE UF.cUsername = :username AND UF.cUsaChatbot = '1';
```

Referencia histórica (ya NO se usa, era el plan cuando la función no tenía seguridad):

```sql
SELECT I.eCodItem, I.cCorrelativo, I.eCodForm
FROM dbo.FORMITEM I
JOIN dbo.FORMULARIO F ON F.eCodForm = I.eCodForm
JOIN dbo.USUARIOFORMULARIO UF ON UF.eCodForm = F.eCodForm AND UF.cUsername = :username AND UF.cUsaChatbot = '1'
WHERE I.eCodForm = :cod_form
  AND ( :tipo = 'SUP' OR F.eCodEmpresa = :cod_empresa )
  AND ( :tipo IN ('SUP','TIC','ADM','CON') OR :es_aprobador = 1 OR I.eCodArea = :cod_area );
```
`tipo`, `cod_empresa`, `cod_area` se leen de `USUARIO` (no del token); `es_aprobador` del claim `isApprover`. Para un solo correlativo basta comprobar que aparece en este conjunto (evita enumerar).

> ⚠️ **Revisado el 2026-09-29 (D36): lo anterior SÍ está implementado ahora en producción.** El script vigente de `UFN_FORMITEM` filtra por el **área del creador** y, para los tipos restringidos, por **creador = @pUsername**, más los registros del **workflow** en los que participa el usuario. **Aun así, no se replica en Python**: la app llama siempre a la función con el `username` del JWT y deja que ella decida (la regla cambia según `cCodTipo` y sería fácil desincronizarse). Reglas completas en `docs/04_SEGURIDAD.md §3`.

## 5. Catálogo (consultas de metadatos)
```sql
-- Formularios permitidos
SELECT F.eCodForm, F.cNombre, F.cPrefijo
FROM dbo.FORMULARIO F JOIN dbo.USUARIOFORMULARIO UF ON UF.eCodForm=F.eCodForm
WHERE UF.cUsername=:username AND UF.cUsaChatbot='1' AND F.cActivo='1';

-- Campos y secciones de un formulario (desde el detalle, filas distintas)
SELECT DISTINCT NombreCampo, EtiquetaCampo, TipoDato, Posicion, Grupo, OrdenGrupo, OrdenItem
FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username);

-- Catálogo de estados del formulario (cabecera)
SELECT DISTINCT Estado FROM dbo.UFN_FORMITEM(:cod_form, :username);

-- Tipos de dato realmente usados (T1.4)
SELECT TipoDato, COUNT(*) FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username) GROUP BY TipoDato;
```
**Limitación:** el catálogo derivado de las funciones solo muestra campos con datos registrados para ese usuario; los campos definidos pero nunca usados no aparecen (aceptable en v1).
(Alternativa más barata: leer `FORMCAMPO`/`FORMGRUPOCAMPO`/`CUERPOGRUPO`/`CUERPOGRUPOOPCION` directamente; validar nombres de columnas en T1.3.) Caché en memoria con TTL (default 10 min).

## 6. Reglas de mapeo
- Checklist: `Valor ∈ {'CUMPLE','NO CUMPLE','NO APLICA'}`. Entradas del usuario "no cumple", "incumple", "NC" → `NO CUMPLE`; "n/a", "no aplica" → `NO APLICA`.
- Correlativo: regex `^[A-Z]{2,6}\d{4,}$` (mayúsculas); extraer del texto libre. Prefijo = letras iniciales.

### 6.1 Comparar un campo de fecha (2026-09-29, D58)
Los campos `DATE` del detalle se guardan en **ISO-8601 UTC** (`2026-07-17T05:00:00.000` = medianoche
en Lima), así que comparar contra `'2026-09-29'` a secas mueve el borde del día cinco horas. La
regla: **la comparación es por día completo en hora de Lima** y se implementa convirtiendo el día a
**instantes UTC** en `catalog/datatypes.py` (único sitio donde vive la zona horaria) y comparando
instantes en el SQL:

```sql
-- «vencidos antes de hoy» y «vencidos hasta hoy inclusive»
TRY_CAST(Valor AS DATETIME) <  :valor_hasta   -- <  D  → hasta = D 00:00 Lima (05:00Z)
TRY_CAST(Valor AS DATETIME) <  :valor_hasta   -- <= D  → hasta = D+1 00:00 Lima (05:00Z)
TRY_CAST(Valor AS DATETIME) >= :valor_desde   -- >= D  → desde = D 00:00 Lima
TRY_CAST(Valor AS DATETIME) >= :valor_desde   -- >  D  → desde = D+1 00:00 Lima
```
Un `Valor` vacío o no convertible da `NULL` y no cumple ninguna comparación: **«sin dato» no es
«vencido»**. Los operadores de rango solo se admiten en campos de fecha (`admite_rango`); en
texto, listas o números se devuelve `ARGUMENTO_INVALIDO` en lugar de un cero engañoso.

> ⚠️ **Trampa de SQL Server (encontrada el 2026-09-29 por la prueba que recalcula el conteo en
> Python):** `TRY_CAST('' AS DATETIME)` **no** devuelve `NULL`, devuelve `1900-01-01` (la «fecha
> cero»). Los registros sin fecha de vencimiento entraron en el rango de «vencidos» y se contaban
> de más (418 en lugar de 415 en el 1092). Por eso el filtro descarta explícitamente los mismos
> tokens que `datatypes.es_sin_dato` (`''`, `null`, `none`, `nan`, `-`) **antes** de castear. No
> aplica a `DECIMAL`, donde `TRY_CAST('' AS DECIMAL)` sí es `NULL`.
(Verificado 2026-09-29 con `FECHADEVENCIMIENTO` del formulario 1092: las tres variantes de casteo
coinciden en **418** de 426 registros con fecha, y la verdad se recalcula en Python en las pruebas
de integración.)
- RUC: 11 dígitos (Perú); aceptar como valor de campo etiquetado "contratista/empresa/RUC".
- Fechas: `FechaRegistro` (datetime, servidor); filtros `desde`/`hasta` inclusivos por día. Campos de tipo fecha en `Valor`: `TRY_CAST(Valor AS DATE)` y nunca comparar como texto (formato por confirmar, T1.4).
- Booleanos `SI/NO` (`Anulado`, `Finalizado`, preguntas `TEXT` de pie): normalización en `09 §4`.
- `Valor` vacío/`NULL` (campos opcionales) se ignora en agregaciones y se informa como "sin dato" (nunca 0).
- Tipos: solo `NUMERIC` admite `SUM/AVG/MIN/MAX`; validar `TipoDato` contra el catálogo antes de ejecutar (`09 §3.1`).
