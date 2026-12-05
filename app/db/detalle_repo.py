"""Acceso al **detalle** de los registros (`UFN_FORMITEM_DETALLE`).

Una fila por campo o respuesta de checklist (modelo largo). Todos los valores se interpretan
según su `TipoDato` con `app.catalog.datatypes` (`docs/09_DICCIONARIO_DATOS.md §3`).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Engine

from app.catalog.datatypes import (
    TipoLogico,
    ValorInterpretado,
    admite_operacion,
    interpretar,
    mapear_tipo_dato,
)
from app.db.mssql import run_query

CAMPOS_DEL_FORMULARIO = """
SELECT NombreCampo,
       MAX(EtiquetaCampo) AS EtiquetaCampo,
       MAX(TipoDato) AS TipoDato,
       MAX(Posicion) AS Posicion,
       MAX(Grupo) AS Grupo,
       MAX(TieneListaSeleccion) AS TieneListaSeleccion,
       MIN(OrdenGrupo) AS OrdenGrupo
FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
GROUP BY NombreCampo
ORDER BY OrdenGrupo, NombreCampo
"""

# `GROUP BY CodItem` + `HAVING COUNT(*) > 0` evita la fila de agregados vacía cuando el
# campo no existe, y `MAX` resuelve las filas duplicadas de las listas mal formadas (RF-22).
VALOR_DE_CAMPO = """
SELECT CodItem,
       MAX(Correlativo) AS Correlativo,
       MAX(NombreCampo) AS NombreCampo,
       MAX(EtiquetaCampo) AS EtiquetaCampo,
       MAX(TipoDato) AS TipoDato,
       MAX(Posicion) AS Posicion,
       MAX(Valor) AS Valor,
       MAX(TieneListaSeleccion) AS TieneListaSeleccion,
       MAX(ValorListaSeleccion) AS ValorListaSeleccion
FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
WHERE Correlativo = :correlativo AND NombreCampo = :campo
GROUP BY CodItem
HAVING COUNT(*) > 0
"""

CAMPOS_DEL_REGISTRO = """
SELECT NombreCampo,
       MAX(EtiquetaCampo) AS EtiquetaCampo,
       MAX(TipoDato) AS TipoDato,
       MAX(Posicion) AS Posicion,
       MAX(Grupo) AS Grupo,
       MAX(TieneListaSeleccion) AS TieneListaSeleccion,
       MAX(Valor) AS Valor,
       MAX(ValorListaSeleccion) AS ValorListaSeleccion,
       MIN(OrdenGrupo) AS OrdenGrupo,
       MIN(OrdenItem) AS OrdenItem
FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
WHERE Correlativo = :correlativo
GROUP BY CodItem, NombreCampo
ORDER BY OrdenGrupo, OrdenItem, NombreCampo
"""

VALORES_DE_LISTA = """
SELECT Valor AS codigo, ValorListaSeleccion AS mostrado, COUNT(*) AS n
FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
WHERE NombreCampo = :campo AND TieneListaSeleccion = 'SI'
GROUP BY Valor, ValorListaSeleccion
ORDER BY n DESC, Valor
"""

# El filtro acepta tanto el código como el **valor mostrado** (RF-20).
_FILTRO_POR_VALOR = """
      AND (Valor = :valor
           OR LTRIM(RTRIM(ValorListaSeleccion)) COLLATE Latin1_General_CI_AI
              = :valor COLLATE Latin1_General_CI_AI)
"""

# Comparación por **rango** de un campo de fecha, además de la igualdad por valor.
#
# Los `DATE` del detalle llegan en ISO-8601 **UTC** (`2026-07-17T05:00:00.000` = medianoche en
# Lima), así que los dos límites se envían **ya convertidos a UTC** y aquí solo se comparan
# instantes: la regla de la zona horaria vive en `catalog/datatypes.py` (una sola vez). El límite
# que sea `NULL` no acota por ese lado.
#
# **Por qué se excluyen los vacíos a mano:** en SQL Server `TRY_CAST('' AS DATETIME)` **no** es
# `NULL`, es `1900-01-01` (la «fecha cero»), así que los registros *sin dato* entrarían en
# cualquier rango y se contarían como vencidos. Se descartan los mismos valores que
# `datatypes.es_sin_dato` (`''`, `null`, `none`, `nan`, `-`) para que el SQL y el intérprete de
# tipos coincidan siempre: «sin dato» no es una fecha.
VALORES_SIN_DATO = "('', 'null', 'none', 'nan', '-')"

#: Condiciones sobre **otros** campos del mismo registro que admite el SQL, como máximo.
#: Es un número fijo porque el SQL nunca se concatena (RF-2): las condiciones que no se usan
#: llegan nulas y se anulan solas.
MAX_FILTROS = 3

# Condición adicional sobre **otro** campo del mismo registro (T9.9).
#
# Nació de una pregunta real: «¿cuántos comprobantes aceptados por SUNAT que están afectos a
# detracción tienen pendiente el pago de la autodetracción?» son **tres** condiciones del detalle a
# la vez. La auditoría del turno enseña al modelo pidiendo exactamente esta llamada
# (`contar_registros_por_campo` con `filtros`) y recibiendo un rechazo por argumento inválido; luego
# contó cada condición por separado (414, 149, 148) y cerró con la reserva honesta, porque la
# intersección no se obtiene sumando ni restando conteos: la tiene que calcular SQL.
#
# Se resuelve con `EXISTS` correlacionado en lugar de con un pivote para que el camino **sin**
# filtros siga siendo exactamente el de antes —el que vigilan F1–F5, C3, F6 y F8— sin tocar una
# línea: con `:fN_campo` nulo la condición entera es cierta y el optimizador la ignora.
_FILTRO_POR_OTRO_CAMPO = """
      AND (:f{numero}_campo IS NULL OR EXISTS (
          SELECT 1
          FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username) e{numero}
          WHERE e{numero}.CodItem = {correlacion}
            AND e{numero}.NombreCampo = :f{numero}_campo
            AND (e{numero}.Valor = :f{numero}_valor
                 OR LTRIM(RTRIM(e{numero}.ValorListaSeleccion)) COLLATE Latin1_General_CI_AI
                    = :f{numero}_valor COLLATE Latin1_General_CI_AI)
      ))
"""


def filtros_adicionales(correlacion: str) -> str:
    """Las `MAX_FILTROS` condiciones sobre otros campos, ya resueltas a SQL estático (T9.9).

    `correlacion` es la columna `CodItem` contra la que se correlaciona cada `EXISTS`: el registro
    que se está contando o listando.
    """
    return "".join(
        _FILTRO_POR_OTRO_CAMPO.format(numero=numero, correlacion=correlacion)
        for numero in range(1, MAX_FILTROS + 1)
    )


# Valores que **existen** en un campo, con cuántos registros los tienen (T9.9b).
#
# Sirve para distinguir dos ceros que no significan lo mismo: «ese valor no existe en ese campo»
# (un error del agente, que con esta lista puede corregirse) y «el cruce de condiciones no tiene
# registros» (un dato). Nació de un fallo real: el agente preguntó por «Consulta de Validez CPE
# SUNAT = ACEPTADO» —un campo CALCULADO que guarda la trama de la consulta, no un estado— y la
# herramienta respondió **0**, que el usuario lee como «no hay ninguno» cuando el dato estaba en
# otro campo («Respuesta de Validez CPE SUNAT»). Solo se consulta cuando el conteo ya dio 0.
VALORES_DEL_CAMPO = f"""
SELECT TOP (:limite)
       COALESCE(NULLIF(LTRIM(RTRIM(ValorListaSeleccion)), ''), LTRIM(RTRIM(Valor))) AS valor,
       COUNT(DISTINCT CodItem) AS registros
FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
WHERE NombreCampo = :campo
  AND LTRIM(RTRIM(ISNULL(Valor, ''))) COLLATE Latin1_General_CI_AI NOT IN {VALORES_SIN_DATO}
GROUP BY COALESCE(NULLIF(LTRIM(RTRIM(ValorListaSeleccion)), ''), LTRIM(RTRIM(Valor)))
ORDER BY registros DESC, valor
"""


_FILTRO_POR_RANGO = f"""
      AND (
          -- Sin límites: se comparan por igualdad (comportamiento de siempre).
          (:valor_desde IS NULL AND :valor_hasta IS NULL
           AND (Valor = :valor
                OR LTRIM(RTRIM(ValorListaSeleccion)) COLLATE Latin1_General_CI_AI
                   = :valor COLLATE Latin1_General_CI_AI))
          OR (:valor_desde IS NOT NULL OR :valor_hasta IS NOT NULL)
             AND LTRIM(RTRIM(Valor)) COLLATE Latin1_General_CI_AI
                 NOT IN {VALORES_SIN_DATO}
             AND (
                 (:valor_desde IS NULL OR TRY_CAST(Valor AS DATETIME) >= :valor_desde)
             AND (:valor_hasta IS NULL OR TRY_CAST(Valor AS DATETIME) < :valor_hasta)
             )
      )
"""

CONTAR_POR_VALOR = f"""
SELECT COUNT(DISTINCT CodItem) AS n
FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
WHERE NombreCampo = :campo
{_FILTRO_POR_VALOR}
"""

# Cabecera (estado/fechas) ∩ detalle (atributo): cuenta registros, no filas (RF-22).
# Admite igualdad por valor **o** rango de fechas (`_FILTRO_POR_RANGO`), que es lo que hace falta
# para «¿cuántos comprobantes han vencido antes de hoy?».
CONTAR_POR_VALOR_Y_CABECERA = f"""
WITH cab AS (
    SELECT CodItem
    FROM dbo.UFN_FORMITEM(:cod_form, :username)
    WHERE (:estado IS NULL OR Estado = :estado)
      AND (:anulado IS NULL OR Anulado = :anulado)
      AND (:finalizado IS NULL OR Finalizado = :finalizado)
      AND (:desde IS NULL OR FechaRegistro >= :desde)
      AND (:hasta IS NULL OR FechaRegistro < DATEADD(DAY, 1, :hasta))
),
det AS (
    SELECT DISTINCT CodItem
    FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
    WHERE NombreCampo = :campo
{_FILTRO_POR_RANGO}
)
SELECT COUNT(*) AS n FROM cab WHERE CodItem IN (SELECT CodItem FROM det)
{filtros_adicionales("cab.CodItem")}
"""

# Listado por el valor de un campo del detalle, cruzado con la cabecera (T9.6).
#
# Es el par que faltaba de `CONTAR_POR_VALOR_Y_CABECERA`: hay preguntas que no piden **cuántos**
# sino **cuáles** («¿qué comprobantes vencen en octubre?», «¿cuáles de agosto están afectos a
# detracción?»). Sin esta consulta el agente solo podía contar (uno) y, para dar la lista, acababa
# pidiendo el valor de cada registro hasta agotar el turno; la respuesta era la reserva honesta
# («no he podido cerrar la consulta»).
#
# Se devuelve el **valor ya mostrado** del campo (el que el usuario reconoce) y se ordena por
# correlativo, que es un orden estable y predecible para una lista (`TOP :limite`).
#
# El detalle trae **una fila por respuesta** y puede repetir el mismo campo y registro (RF-22): con
# `DISTINCT CodItem, Valor, mostrado` el mismo comprobante entraba dos veces en el `TOP` y la lista
# salía recortada a la mitad (medido en T9.9: 25 correlativos de 142 registros). Con `GROUP BY
# CodItem` la consulta devuelve **una fila por registro**, que es lo que el tope tiene que contar.
LISTAR_POR_VALOR_Y_CABECERA = f"""
WITH cab AS (
    SELECT CodItem, Correlativo, Estado
    FROM dbo.UFN_FORMITEM(:cod_form, :username)
    WHERE (:estado IS NULL OR Estado = :estado)
      AND (:anulado IS NULL OR Anulado = :anulado)
      AND (:finalizado IS NULL OR Finalizado = :finalizado)
      AND (:desde IS NULL OR FechaRegistro >= :desde)
      AND (:hasta IS NULL OR FechaRegistro < DATEADD(DAY, 1, :hasta))
),
det AS (
    SELECT CodItem,
           MAX(Valor) AS valor,
           MAX(LTRIM(RTRIM(ISNULL(ValorListaSeleccion, '')))) AS mostrado
    FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
    WHERE NombreCampo = :campo
{_FILTRO_POR_RANGO}
    GROUP BY CodItem
)
SELECT TOP (:limite) cab.Correlativo AS correlativo, d.valor AS valor,
       d.mostrado AS mostrado, cab.Estado AS estado
FROM det d
JOIN cab ON cab.CodItem = d.CodItem
{filtros_adicionales("d.CodItem")}
ORDER BY cab.Correlativo
"""

# Agrupación por el valor de un campo, ordenada de mayor a menor (D66).
#
# Es lo que responde «¿cuál es la contratista con más comprobantes rechazados?» con **una sola
# consulta**: el `GROUP BY` lo hace SQL Server, así que la cifra no depende de que el modelo cuente
# bien una lista. Antes de esto no había forma de agrupar y el agente acabó pidiendo el valor de
# los 36 registros y contándolos él mismo… mal.
#
# Se cuenta `DISTINCT cab.Correlativo` porque el detalle **duplica filas** en los campos con lista
# de selección (RF-22): contar filas daría de más. Se usa el valor **mostrado** cuando existe
# (`ValorListaSeleccion`, que es lo que el usuario reconoce) y se descartan los «sin dato».
AGRUPAR_POR_VALOR = f"""
WITH cab AS (
    SELECT CodItem, Correlativo
    FROM dbo.UFN_FORMITEM(:cod_form, :username)
    WHERE (:estado IS NULL OR Estado = :estado)
      AND (:anulado IS NULL OR Anulado = :anulado)
      AND (:finalizado IS NULL OR Finalizado = :finalizado)
      AND (:desde IS NULL OR FechaRegistro >= :desde)
      AND (:hasta IS NULL OR FechaRegistro < DATEADD(DAY, 1, :hasta))
),
det AS (
    SELECT CodItem,
           LTRIM(RTRIM(COALESCE(NULLIF(ValorListaSeleccion, ''), Valor))) AS valor
    FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
    WHERE NombreCampo = :campo
      AND LTRIM(RTRIM(ISNULL(Valor, ''))) COLLATE Latin1_General_CI_AI
          NOT IN {VALORES_SIN_DATO}
)
SELECT TOP (:limite) d.valor AS valor,
       COUNT(DISTINCT cab.Correlativo) AS registros
FROM det d
JOIN cab ON cab.CodItem = d.CodItem
GROUP BY d.valor
ORDER BY registros DESC, d.valor
"""

# El mismo ranking, pero restringido por hasta 3 condiciones sobre **otros** campos del registro
# (T9.14): «el tipo de moneda más usado **por el proveedor X**».
#
# Es una variante y no el SQL de siempre por el mismo motivo que `AGREGACION_FILTRADA` (D43): el
# pivote recorre el detalle entero y no se quiere pagar ese pase cuando no hay filtros. La
# condición se anula con `:fN_campo IS NULL`, así que la variante de siempre sigue siendo la que
# corren los casos que ya existían (`F6`/`F7` del golden).
#
# ⚠️ **Esta consulta faltaba, y su ausencia era peor que un hueco.** La herramienta resolvía y
# **mostraba** los filtros en su respuesta —«Tipo de moneda con más registros… (proveedor = X)»—
# pero el conteo se hacía **sin** ellos: devolvía el ranking de **todo el formulario** con la
# etiqueta del filtro puesta. Medido en uso real: para un proveedor con **2** comprobantes contestó
# «USD: 236; Soles: 190» (los 426 del formulario) y, en otra pasada, gastó las 8 iteraciones
# intentando cuadrar el número (`turno_sin_concluir`). El pivote deja una fila por registro, así
# que las filas duplicadas de las listas no cuentan de más (D28).
AGRUPAR_POR_VALOR_FILTRADO = f"""
WITH cab AS (
    SELECT CodItem, Correlativo
    FROM dbo.UFN_FORMITEM(:cod_form, :username)
    WHERE (:estado IS NULL OR Estado = :estado)
      AND (:anulado IS NULL OR Anulado = :anulado)
      AND (:finalizado IS NULL OR Finalizado = :finalizado)
      AND (:desde IS NULL OR FechaRegistro >= :desde)
      AND (:hasta IS NULL OR FechaRegistro < DATEADD(DAY, 1, :hasta))
),
det AS (
    SELECT CodItem,
           LTRIM(RTRIM(COALESCE(NULLIF(ValorListaSeleccion, ''), Valor))) AS valor
    FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
    WHERE NombreCampo = :campo
      AND LTRIM(RTRIM(ISNULL(Valor, ''))) COLLATE Latin1_General_CI_AI
          NOT IN {VALORES_SIN_DATO}
),
piv AS (
    SELECT CodItem,
           MAX(CASE WHEN NombreCampo = :f1_campo
                    THEN LTRIM(RTRIM(ValorListaSeleccion)) END) AS f1_mostrado,
           MAX(CASE WHEN NombreCampo = :f1_campo THEN Valor END) AS f1_codigo,
           MAX(CASE WHEN NombreCampo = :f2_campo
                    THEN LTRIM(RTRIM(ValorListaSeleccion)) END) AS f2_mostrado,
           MAX(CASE WHEN NombreCampo = :f2_campo THEN Valor END) AS f2_codigo,
           MAX(CASE WHEN NombreCampo = :f3_campo
                    THEN LTRIM(RTRIM(ValorListaSeleccion)) END) AS f3_mostrado,
           MAX(CASE WHEN NombreCampo = :f3_campo THEN Valor END) AS f3_codigo
    FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
    GROUP BY CodItem
)
SELECT TOP (:limite) d.valor AS valor,
       COUNT(DISTINCT cab.Correlativo) AS registros
FROM det d
JOIN cab ON cab.CodItem = d.CodItem
LEFT JOIN piv p ON p.CodItem = d.CodItem
WHERE (:f1_campo IS NULL OR p.f1_codigo = :f1_valor
       OR p.f1_mostrado COLLATE Latin1_General_CI_AI = :f1_valor COLLATE Latin1_General_CI_AI)
  AND (:f2_campo IS NULL OR p.f2_codigo = :f2_valor
       OR p.f2_mostrado COLLATE Latin1_General_CI_AI = :f2_valor COLLATE Latin1_General_CI_AI)
  AND (:f3_campo IS NULL OR p.f3_codigo = :f3_valor
       OR p.f3_mostrado COLLATE Latin1_General_CI_AI = :f3_valor COLLATE Latin1_General_CI_AI)
GROUP BY d.valor
ORDER BY registros DESC, d.valor
"""

# Agrupación por un campo **agregando otro numérico** (T9.8): «los 5 proveedores con mayor importe
# facturado en soles» es `GROUP BY PROVEEDOR` + `SUM(IMPORTE)`, y hasta ahora no existía: se podía
# contar por grupo (`AGRUPAR_POR_VALOR`) o sumar sin agrupar (`AGREGACION*`), pero no las dos cosas.
#
# Medido en uso real antes de escribirlo: el agente intentó las dos por separado —un ranking por
# **conteo** (que da otro orden: el primero por número de comprobantes es el quinto por importe) y
# la suma filtrada de **un solo** proveedor— hasta agotar el turno.
#
# El pivote es el de `AGREGACION_FILTRADA` con el campo de grupo añadido: una fila por registro
# (RF-22), así las filas duplicadas de las listas no inflan la suma ni el conteo. El ranking sale
# **siempre de mayor a menor** (`total DESC`): el sentido ascendente no es un caso de uso aquí
# (T9.15 lo añadió al **listado**, que sí distingue «los últimos» de «los primeros»).
AGRUPAR_POR_VALOR_NUMERICO = """
WITH cab AS (
    SELECT CodItem, Correlativo
    FROM dbo.UFN_FORMITEM(:cod_form, :username)
    WHERE (:estado IS NULL OR Estado = :estado)
      AND (:anulado IS NULL OR Anulado = :anulado)
      AND (:finalizado IS NULL OR Finalizado = :finalizado)
      AND (:desde IS NULL OR FechaRegistro >= :desde)
      AND (:hasta IS NULL OR FechaRegistro < DATEADD(DAY, 1, :hasta))
),
det AS (
    SELECT CodItem, NombreCampo, Valor,
           LTRIM(RTRIM(ValorListaSeleccion)) AS mostrado
    FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
),
piv AS (
    SELECT CodItem,
           MAX(CASE WHEN NombreCampo = :campo_grupo
                    THEN COALESCE(NULLIF(mostrado, ''), Valor) END) AS grupo,
           MAX(CASE WHEN NombreCampo = :campo_valor
                    THEN TRY_CAST(Valor AS DECIMAL(18,4)) END) AS v,
           MAX(CASE WHEN NombreCampo = :f1_campo THEN mostrado END) AS f1_mostrado,
           MAX(CASE WHEN NombreCampo = :f1_campo THEN Valor END) AS f1_codigo,
           MAX(CASE WHEN NombreCampo = :f2_campo THEN mostrado END) AS f2_mostrado,
           MAX(CASE WHEN NombreCampo = :f2_campo THEN Valor END) AS f2_codigo,
           MAX(CASE WHEN NombreCampo = :f3_campo THEN mostrado END) AS f3_mostrado,
           MAX(CASE WHEN NombreCampo = :f3_campo THEN Valor END) AS f3_codigo
    FROM det
    GROUP BY CodItem
)
SELECT TOP (:limite) p.grupo AS valor,
       SUM(p.v) AS total, AVG(p.v) AS promedio, MIN(p.v) AS minimo, MAX(p.v) AS maximo,
       COUNT(p.v) AS registros
FROM piv p
JOIN cab ON cab.CodItem = p.CodItem
WHERE LTRIM(RTRIM(ISNULL(p.grupo, ''))) <> ''
  AND p.v IS NOT NULL
  AND (:f1_campo IS NULL OR p.f1_codigo = :f1_valor
       OR p.f1_mostrado COLLATE Latin1_General_CI_AI = :f1_valor COLLATE Latin1_General_CI_AI)
  AND (:f2_campo IS NULL OR p.f2_codigo = :f2_valor
       OR p.f2_mostrado COLLATE Latin1_General_CI_AI = :f2_valor COLLATE Latin1_General_CI_AI)
  AND (:f3_campo IS NULL OR p.f3_codigo = :f3_valor
       OR p.f3_mostrado COLLATE Latin1_General_CI_AI = :f3_valor COLLATE Latin1_General_CI_AI)
GROUP BY p.grupo
ORDER BY total DESC, p.grupo
"""

#: Columna del SQL que corresponde a cada agregación admitida (lista blanca, sin interpolación).
COLUMNAS_AGREGADAS: dict[str, str] = {
    "SUM": "total",
    "AVG": "promedio",
    "MIN": "minimo",
    "MAX": "maximo",
}

# Pivote de una sola pasada al detalle: valor del campo pedido + hasta 3 filtros por
# valor mostrado. El número de filtros es fijo (SQL estático, sin concatenación).
EXTREMO_NUMERICO = """
WITH cab AS (
    SELECT CodItem
    FROM dbo.UFN_FORMITEM(:cod_form, :username)
    WHERE (:desde IS NULL OR FechaRegistro >= :desde)
      AND (:hasta IS NULL OR FechaRegistro < DATEADD(DAY, 1, :hasta))
),
det AS (
    SELECT CodItem, Correlativo, NombreCampo, Valor,
           LTRIM(RTRIM(ValorListaSeleccion)) AS mostrado
    FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
),
piv AS (
    SELECT CodItem,
           MAX(Correlativo) AS correlativo,
           MAX(CASE WHEN NombreCampo = :campo THEN TRY_CAST(Valor AS DECIMAL(18,4)) END) AS valor,
           MAX(CASE WHEN NombreCampo = :campo THEN mostrado END) AS valor_mostrado,
           MAX(CASE WHEN NombreCampo = :f1_campo THEN mostrado END) AS f1_mostrado,
           MAX(CASE WHEN NombreCampo = :f1_campo THEN Valor END) AS f1_codigo,
           MAX(CASE WHEN NombreCampo = :f2_campo THEN mostrado END) AS f2_mostrado,
           MAX(CASE WHEN NombreCampo = :f2_campo THEN Valor END) AS f2_codigo,
           MAX(CASE WHEN NombreCampo = :f3_campo THEN mostrado END) AS f3_mostrado,
           MAX(CASE WHEN NombreCampo = :f3_campo THEN Valor END) AS f3_codigo
    FROM det
    GROUP BY CodItem
)
SELECT TOP (:limite) p.correlativo, p.valor, p.valor_mostrado,
       p.f1_mostrado, p.f2_mostrado, p.f3_mostrado
FROM piv p
JOIN cab ON cab.CodItem = p.CodItem
WHERE p.valor IS NOT NULL
  AND (:f1_campo IS NULL OR p.f1_codigo = :f1_valor
       OR p.f1_mostrado COLLATE Latin1_General_CI_AI = :f1_valor COLLATE Latin1_General_CI_AI)
  AND (:f2_campo IS NULL OR p.f2_codigo = :f2_valor
       OR p.f2_mostrado COLLATE Latin1_General_CI_AI = :f2_valor COLLATE Latin1_General_CI_AI)
  AND (:f3_campo IS NULL OR p.f3_codigo = :f3_valor
       OR p.f3_mostrado COLLATE Latin1_General_CI_AI = :f3_valor COLLATE Latin1_General_CI_AI)
ORDER BY CASE WHEN :direccion = 'MAX' THEN p.valor END DESC,
         CASE WHEN :direccion = 'MIN' THEN p.valor END ASC
"""

CHECKLIST = """
SELECT Valor, COUNT(*) AS n
FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
WHERE TipoDato = 'CHECKLIST'
  AND (:correlativo IS NULL OR Correlativo = :correlativo)
  AND (:seccion IS NULL
       OR Grupo COLLATE Latin1_General_CI_AI = :seccion COLLATE Latin1_General_CI_AI)
GROUP BY Valor
ORDER BY n DESC, Valor
"""

# La sección de un ítem de checklist es su `Grupo`: el mismo `GROUP BY` del conteo, con la sección
# añadida. Sirve para lo que ninguna otra consulta podía responder —«los NO CUMPLE **por sección**»,
# que es el ejemplo literal de US-11— y para dibujarlo: hasta T9.17 había que pedir una llamada por
# sección, y la lista de secciones no la devolvía nadie.
CHECKLIST_POR_SECCION = """
SELECT Grupo AS seccion, Valor, COUNT(*) AS n
FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
WHERE TipoDato = 'CHECKLIST'
  AND (:correlativo IS NULL OR Correlativo = :correlativo)
GROUP BY Grupo, Valor
ORDER BY Grupo, Valor
"""

AGREGACION = """
WITH valores AS (
    SELECT TRY_CAST(Valor AS DECIMAL(18,4)) AS v
    FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
    WHERE NombreCampo = :campo
      AND TipoDato = 'NUMERIC'
      AND (:desde IS NULL OR FechaRegistro >= :desde)
      AND (:hasta IS NULL OR FechaRegistro < DATEADD(DAY, 1, :hasta))
)
SELECT SUM(v) AS suma, AVG(v) AS promedio, MIN(v) AS minimo, MAX(v) AS maximo, COUNT(v) AS n
FROM valores
"""

# Agregación **por registro** con hasta 3 filtros por el valor (código o mostrado) de otros
# campos. Igual que el extremo, el pivote evita que las filas duplicadas de las listas inflen la
# suma (RF-22) y el número de filtros es fijo: el SQL nunca se concatena (RF-2).
AGREGACION_FILTRADA = """
WITH cab AS (
    SELECT CodItem
    FROM dbo.UFN_FORMITEM(:cod_form, :username)
    WHERE (:desde IS NULL OR FechaRegistro >= :desde)
      AND (:hasta IS NULL OR FechaRegistro < DATEADD(DAY, 1, :hasta))
),
det AS (
    SELECT CodItem, NombreCampo, Valor,
           LTRIM(RTRIM(ValorListaSeleccion)) AS mostrado
    FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
),
piv AS (
    SELECT CodItem,
           MAX(CASE WHEN NombreCampo = :campo THEN TRY_CAST(Valor AS DECIMAL(18,4)) END) AS v,
           MAX(CASE WHEN NombreCampo = :f1_campo THEN mostrado END) AS f1_mostrado,
           MAX(CASE WHEN NombreCampo = :f1_campo THEN Valor END) AS f1_codigo,
           MAX(CASE WHEN NombreCampo = :f2_campo THEN mostrado END) AS f2_mostrado,
           MAX(CASE WHEN NombreCampo = :f2_campo THEN Valor END) AS f2_codigo,
           MAX(CASE WHEN NombreCampo = :f3_campo THEN mostrado END) AS f3_mostrado,
           MAX(CASE WHEN NombreCampo = :f3_campo THEN Valor END) AS f3_codigo
    FROM det
    GROUP BY CodItem
)
SELECT SUM(p.v) AS suma, AVG(p.v) AS promedio, MIN(p.v) AS minimo, MAX(p.v) AS maximo,
       COUNT(p.v) AS n
FROM piv p
JOIN cab ON cab.CodItem = p.CodItem
WHERE (:f1_campo IS NULL OR p.f1_codigo = :f1_valor
       OR p.f1_mostrado COLLATE Latin1_General_CI_AI = :f1_valor COLLATE Latin1_General_CI_AI)
  AND (:f2_campo IS NULL OR p.f2_codigo = :f2_valor
       OR p.f2_mostrado COLLATE Latin1_General_CI_AI = :f2_valor COLLATE Latin1_General_CI_AI)
  AND (:f3_campo IS NULL OR p.f3_codigo = :f3_valor
       OR p.f3_mostrado COLLATE Latin1_General_CI_AI = :f3_valor COLLATE Latin1_General_CI_AI)
"""

MONEDA_DEL_REGISTRO = """
SELECT TOP (1) Valor
FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
WHERE Correlativo = :correlativo AND NombreCampo = 'MONEDA'
"""


@dataclass(frozen=True, slots=True)
class CampoCatalogo:
    """Metadato de un campo del formulario."""

    nombre_campo: str
    etiqueta: str
    tipo_dato: str
    posicion: str
    grupo: str
    tiene_lista: bool = False

    @classmethod
    def desde_fila(cls, fila: Mapping[str, Any]) -> CampoCatalogo:
        return cls(
            nombre_campo=str(fila["NombreCampo"] or ""),
            etiqueta=str(fila["EtiquetaCampo"] or ""),
            tipo_dato=str(fila["TipoDato"] or ""),
            posicion=str(fila["Posicion"] or ""),
            grupo=str(fila["Grupo"] or ""),
            tiene_lista=str(fila.get("TieneListaSeleccion") or "").upper() == "SI",
        )

    @property
    def texto_busqueda(self) -> str:
        """Texto con el que se compara la pregunta del usuario (`09 §3.3`)."""
        return f"{self.etiqueta} {self.nombre_campo} {self.grupo}"


@dataclass(frozen=True, slots=True)
class ValorDeLista:
    """Par código ↔ valor mostrado de una lista de selección."""

    codigo: str
    mostrado: str
    repeticiones: int = 0


@dataclass(frozen=True, slots=True)
class ValorDeCampo:
    """Valor de un campo ya interpretado según su tipo."""

    correlativo: str
    nombre_campo: str
    etiqueta: str
    tipo_dato: str
    posicion: str
    valor: ValorInterpretado
    tiene_lista: bool = False

    @property
    def texto(self) -> str:
        """Texto listo para responder (usa el valor mostrado si existe, RF-20)."""
        return self.valor.texto

    @property
    def valor_mostrado(self) -> str | None:
        """Valor que ve el usuario en el formulario (`ValorListaSeleccion`)."""
        return self.valor.valor_mostrado

    @property
    def codigo(self) -> str:
        """Código almacenado en `Valor`."""
        return self.valor.valor_crudo


@dataclass(frozen=True, slots=True)
class ResumenChecklist:
    """Conteo de respuestas de checklist por resultado."""

    coincidencias: int
    total_evaluados: int
    desglose: dict[str, int] = field(default_factory=dict)

    @property
    def porcentaje_cumplimiento(self) -> float | None:
        """`CUMPLE / (CUMPLE + NO CUMPLE)`; excluye `NO APLICA` (docs/09 §5)."""
        cumple = self.desglose.get("CUMPLE", 0)
        no_cumple = self.desglose.get("NO CUMPLE", 0)
        evaluados = cumple + no_cumple
        if evaluados == 0:
            return None
        return round(cumple * 100 / evaluados, 2)


@dataclass(frozen=True, slots=True)
class ResumenDeSeccion:
    """Desglose de checklist de **una** sección del formulario."""

    seccion: str
    desglose: dict[str, int] = field(default_factory=dict)

    @property
    def total(self) -> int:
        """Ítems evaluados en la sección (los tres resultados, incluido `NO APLICA`)."""
        return sum(self.desglose.values())

    def coincidencias(self, resultado: str) -> int:
        """Ítems de la sección con ese resultado (0 si no hay ninguno, que es un dato)."""
        return self.desglose.get(resultado, 0)


@dataclass(frozen=True, slots=True)
class ResumenNumerico:
    """Resultado de una agregación sobre un campo numérico."""

    operacion: str
    valor: Decimal | None
    n: int
    filtros: tuple[tuple[str, str | None], ...] = ()

    @property
    def sin_dato(self) -> bool:
        """`True` si no hubo valores que agregar (distinto de un resultado 0)."""
        return self.n == 0 or self.valor is None


def _valor_mostrado(fila: Mapping[str, Any]) -> str | None:
    """Valor mostrado de la lista de selección, solo si el campo tiene lista (RF-20)."""
    if str(fila.get("TieneListaSeleccion") or "").upper() != "SI":
        return None
    return str(fila.get("ValorListaSeleccion") or "").strip() or None


def listar_campos(
    cod_form: int,
    username: str,
    *,
    engine: Engine | None = None,
) -> list[CampoCatalogo]:
    """Campos y secciones del formulario, según los datos visibles para el usuario."""
    return [
        CampoCatalogo.desde_fila(fila)
        for fila in run_query(
            CAMPOS_DEL_FORMULARIO, {"cod_form": cod_form, "username": username}, engine=engine
        )
    ]


def listar_valores_de_lista(
    cod_form: int,
    username: str,
    campo: str,
    *,
    engine: Engine | None = None,
) -> list[ValorDeLista]:
    """Pares código ↔ valor mostrado de una lista de selección (RF-20)."""
    valores: list[ValorDeLista] = []
    for fila in run_query(
        VALORES_DE_LISTA,
        {"cod_form": cod_form, "username": username, "campo": campo},
        engine=engine,
    ):
        mostrado = str(fila["mostrado"] or "").strip()
        if not mostrado:
            continue
        valores.append(
            ValorDeLista(
                codigo=str(fila["codigo"] or ""),
                mostrado=mostrado,
                repeticiones=int(fila["n"] or 0),
            )
        )
    return valores


def moneda_del_registro(
    cod_form: int,
    username: str,
    correlativo: str,
    *,
    engine: Engine | None = None,
) -> str | None:
    """Moneda declarada en el registro (`MONEDA`), si existe."""
    filas = run_query(
        MONEDA_DEL_REGISTRO,
        {"cod_form": cod_form, "username": username, "correlativo": correlativo},
        engine=engine,
    )
    if not filas:
        return None
    valor = str(filas[0]["Valor"] or "").strip()
    return valor.upper() or None


def obtener_valor_campo(
    cod_form: int,
    username: str,
    correlativo: str,
    campo: str,
    *,
    engine: Engine | None = None,
) -> ValorDeCampo | None:
    """Devuelve el valor interpretado de un campo, o `None` si no existe."""
    filas = run_query(
        VALOR_DE_CAMPO,
        {"cod_form": cod_form, "username": username, "correlativo": correlativo, "campo": campo},
        engine=engine,
    )
    if not filas:
        return None

    fila = filas[0]
    tipo_dato = str(fila["TipoDato"] or "")
    moneda = None
    if mapear_tipo_dato(tipo_dato) is TipoLogico.NUMERIC:
        moneda = moneda_del_registro(cod_form, username, correlativo, engine=engine)

    return ValorDeCampo(
        correlativo=str(fila["Correlativo"] or correlativo),
        nombre_campo=str(fila["NombreCampo"] or campo),
        etiqueta=str(fila["EtiquetaCampo"] or campo),
        tipo_dato=tipo_dato,
        posicion=str(fila["Posicion"] or ""),
        valor=interpretar(
            fila["Valor"],
            tipo_dato,
            moneda=moneda,
            valor_lista=_valor_mostrado(fila),
        ),
        tiene_lista=str(fila["TieneListaSeleccion"] or "").upper() == "SI",
    )


def listar_campos_del_registro(
    cod_form: int,
    username: str,
    correlativo: str,
    *,
    engine: Engine | None = None,
    limite: int = 200,
) -> list[ValorDeCampo]:
    """Todos los campos de un registro, ya interpretados, con tope de filas."""
    filas = run_query(
        CAMPOS_DEL_REGISTRO,
        {"cod_form": cod_form, "username": username, "correlativo": correlativo},
        engine=engine,
    )
    moneda = moneda_del_registro(cod_form, username, correlativo, engine=engine)
    return [
        ValorDeCampo(
            correlativo=correlativo,
            nombre_campo=str(fila["NombreCampo"] or ""),
            etiqueta=str(fila["EtiquetaCampo"] or ""),
            tipo_dato=str(fila["TipoDato"] or ""),
            posicion=str(fila["Posicion"] or ""),
            valor=interpretar(
                fila["Valor"],
                str(fila["TipoDato"] or ""),
                moneda=moneda,
                valor_lista=_valor_mostrado(fila),
            ),
            tiene_lista=str(fila["TieneListaSeleccion"] or "").upper() == "SI",
        )
        for fila in filas[:limite]
    ]


def contar_por_valor_campo(
    cod_form: int,
    username: str,
    campo: str,
    valor: str,
    *,
    engine: Engine | None = None,
) -> int:
    """Cuenta registros distintos (`CodItem`) cuyo campo vale `valor` (US-2)."""
    filas = run_query(
        CONTAR_POR_VALOR,
        {"cod_form": cod_form, "username": username, "campo": campo, "valor": valor},
        engine=engine,
    )
    return int(filas[0]["n"] or 0) if filas else 0


def contar_checklist(
    cod_form: int,
    username: str,
    resultado: str,
    *,
    correlativo: str | None = None,
    seccion: str | None = None,
    engine: Engine | None = None,
) -> ResumenChecklist:
    """Cuenta respuestas de checklist (US-3, US-4) y devuelve el desglose completo.

    `resultado` debe ser un valor canónico (`CUMPLE`, `NO CUMPLE`, `NO APLICA`);
    `seccion` se compara sin distinguir mayúsculas ni acentos.
    """
    filas = run_query(
        CHECKLIST,
        {
            "cod_form": cod_form,
            "username": username,
            "correlativo": correlativo,
            "seccion": seccion,
        },
        engine=engine,
    )
    desglose = {str(fila["Valor"] or ""): int(fila["n"] or 0) for fila in filas}

    return ResumenChecklist(
        coincidencias=desglose.get(resultado, 0),
        total_evaluados=sum(desglose.values()),
        desglose=desglose,
    )


def contar_checklist_por_seccion(
    cod_form: int,
    username: str,
    *,
    correlativo: str | None = None,
    engine: Engine | None = None,
) -> list[ResumenDeSeccion]:
    """Desglose de checklist **sección a sección** (US-11), en una sola consulta.

    Devuelve las secciones que tienen ítems, en el orden del formulario, con el desglose completo de
    cada una: así una sección con 0 «NO CUMPLE» se puede decir (y dibujar) sin inventar el dato.
    """
    filas = run_query(
        CHECKLIST_POR_SECCION,
        {"cod_form": cod_form, "username": username, "correlativo": correlativo},
        engine=engine,
    )

    secciones: dict[str, dict[str, int]] = {}
    for fila in filas:
        seccion = str(fila["seccion"] or "").strip()
        if not seccion:
            continue
        secciones.setdefault(seccion, {})[str(fila["Valor"] or "")] = int(fila["n"] or 0)

    return [
        ResumenDeSeccion(seccion=nombre, desglose=desglose)
        for nombre, desglose in secciones.items()
    ]


def agregar_campo_numerico(
    cod_form: int,
    username: str,
    campo: str,
    operacion: str,
    *,
    desde: date | None = None,
    hasta: date | None = None,
    filtros: Sequence[FiltroCampo] = (),
    engine: Engine | None = None,
) -> ResumenNumerico:
    """Agrega un campo `NUMERIC` (SUM/AVG/MIN/MAX/COUNT).

    La operación se valida contra una lista blanca y se resuelve sobre columnas fijas:
    nunca se interpola en el SQL (RF-2, `04_SEGURIDAD.md §5`). Con `filtros` la agregación se
    calcula **por registro** sobre los que cumplen las condiciones (hasta 3), que es lo que
    necesita «suma del monto bruto de la contratista X» (RF-22, G12).
    """
    if not admite_operacion("NUMERIC", operacion):
        raise ValueError(f"Operación no permitida: {operacion!r}")

    if len(filtros) > MAX_FILTROS:
        raise ValueError(f"Se admiten como máximo {MAX_FILTROS} filtros")

    parametros: dict[str, Any] = {
        "cod_form": cod_form,
        "username": username,
        "campo": campo,
        "desde": desde,
        "hasta": hasta,
    }
    if filtros:
        # Los huecos se rellenan con NULL: el `WHERE` los ignora y el SQL sigue siendo estático.
        for indice in range(1, MAX_FILTROS + 1):
            filtro = filtros[indice - 1] if indice <= len(filtros) else None
            parametros[f"f{indice}_campo"] = filtro.campo if filtro else None
            parametros[f"f{indice}_valor"] = filtro.valor if filtro else None
        sql = AGREGACION_FILTRADA
    else:
        sql = AGREGACION

    filas = run_query(sql, parametros, engine=engine)
    fila = filas[0] if filas else {}
    columna = {
        "SUM": "suma",
        "AVG": "promedio",
        "MIN": "minimo",
        "MAX": "maximo",
        "COUNT": "n",
    }[operacion.strip().upper()]

    crudo = fila.get(columna)
    valor = Decimal(str(crudo)) if crudo is not None else None
    return ResumenNumerico(
        operacion=operacion.strip().upper(),
        valor=valor,
        n=int(fila.get("n") or 0),
        filtros=tuple((f.campo, f.valor) for f in filtros),
    )


@dataclass(frozen=True, slots=True)
class FiltroCampo:
    """Filtro por el valor (código o mostrado) de otro campo del mismo registro."""

    campo: str
    valor: str


@dataclass(frozen=True, slots=True)
class ExtremoNumerico:
    """Registro con el valor máximo/mínimo de un campo numérico."""

    correlativo: str
    valor: Decimal | None
    valor_mostrado: str | None = None
    filtros: tuple[tuple[str, str | None], ...] = ()

    @property
    def sin_dato(self) -> bool:
        """`True` si ningún registro cumplió los filtros."""
        return self.valor is None


DIRECCIONES = ("MAX", "MIN")


def _parametros_de_filtros(filtros: Sequence[FiltroCampo] = ()) -> dict[str, Any]:
    """Traduce hasta `MAX_FILTROS` condiciones a los parámetros `fN_campo`/`fN_valor` (T9.9).

    Se envían **siempre** los `MAX_FILTROS` juegos de parámetros —nulos los que no se usen— porque
    el SQL es estático: la condición se anula con `:fN_campo IS NULL`.
    """
    if len(filtros) > MAX_FILTROS:
        raise ValueError(f"Se admiten como máximo {MAX_FILTROS} condiciones sobre otros campos")
    parametros: dict[str, Any] = {}
    for numero in range(1, MAX_FILTROS + 1):
        filtro = filtros[numero - 1] if numero <= len(filtros) else None
        parametros[f"f{numero}_campo"] = filtro.campo if filtro else None
        parametros[f"f{numero}_valor"] = filtro.valor if filtro else None
    return parametros


# Campos en los que un valor **sí** existe (T9.9c).
#
# Es la mitad que le faltaba al rechazo de T9.9b: decir que «ACEPTADO» no existe en «Consulta de
# Validez CPE SUNAT» es correcto, pero medido en el golden el agente se quedaba ahí y **preguntaba
# al usuario** por un detalle de nombres de campos en lugar de reintentar. Diciéndole en qué campo
# existe el valor («Respuesta de Validez CPE SUNAT», 414 registros) la corrección es automática.
CAMPOS_CON_EL_VALOR = """
SELECT TOP (:limite) NombreCampo AS campo,
       MAX(EtiquetaCampo) AS etiqueta,
       COUNT(DISTINCT CodItem) AS registros
FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username)
WHERE (Valor = :valor
       OR LTRIM(RTRIM(ValorListaSeleccion)) COLLATE Latin1_General_CI_AI
          = :valor COLLATE Latin1_General_CI_AI)
GROUP BY NombreCampo
ORDER BY registros DESC, campo
"""


def campos_con_el_valor(
    cod_form: int,
    username: str,
    valor: str,
    *,
    limite: int = 3,
    engine: Engine | None = None,
) -> list[tuple[str, str, int]]:
    """`(campo, etiqueta, registros)` donde ese valor existe, de más a menos frecuente (T9.9c)."""
    filas = run_query(
        CAMPOS_CON_EL_VALOR,
        {
            "cod_form": cod_form,
            "username": username,
            "valor": valor,
            "limite": max(1, int(limite)),
        },
        engine=engine,
    )
    return [
        (
            str(fila["campo"] or "").strip(),
            str(fila["etiqueta"] or "").strip() or str(fila["campo"] or "").strip(),
            int(fila["registros"] or 0),
        )
        for fila in filas
        if str(fila["campo"] or "").strip()
    ]


def valores_del_campo(
    cod_form: int,
    username: str,
    campo: str,
    *,
    limite: int = 20,
    engine: Engine | None = None,
) -> list[str]:
    """Valores que **existen** en un campo, de más a menos frecuente (T9.9b).

    Lo usa la capa de tools para no devolver un 0 silencioso cuando el valor pedido no existe en el
    campo: un cero legítimo («no hay ninguno que cumpla el cruce») y un valor que no pertenece a ese
    campo se parecen demasiado en la respuesta.
    """
    filas = run_query(
        VALORES_DEL_CAMPO,
        {
            "cod_form": cod_form,
            "username": username,
            "campo": campo,
            "limite": max(1, int(limite)),
        },
        engine=engine,
    )
    return [str(fila["valor"] or "").strip() for fila in filas if str(fila["valor"] or "").strip()]


def contar_por_valor_y_cabecera(
    cod_form: int,
    username: str,
    campo: str,
    valor: str,
    *,
    valor_desde: datetime | None = None,
    valor_hasta: datetime | None = None,
    estado: str | None = None,
    anulado: bool | None = None,
    finalizado: bool | None = None,
    desde: date | None = None,
    hasta: date | None = None,
    filtros: Sequence[FiltroCampo] = (),
    engine: Engine | None = None,
) -> int:
    """Cuenta registros cuyo atributo vale `valor`, filtrando también por la cabecera.

    Responde preguntas del tipo "¿cuántos comprobantes de agosto están afectos a detracción?": la
    fecha/estado vienen de `UFN_FORMITEM` y el atributo de `UFN_FORMITEM_DETALLE`, contando
    **registros** (RF-22).

    Con `valor_desde`/`valor_hasta` (instantes UTC) el filtro del atributo pasa a ser un **rango**
    en lugar de una igualdad: es lo que responde «¿cuántos han vencido antes de hoy?» sin traerse
    las filas a memoria. Los límites se calculan en `catalog/datatypes.rango_de_fecha`.

    Con `filtros` se **conjuntan** hasta `MAX_FILTROS` condiciones sobre otros campos del mismo
    registro: es lo que responde «¿cuántos aceptados por SUNAT afectos a detracción tienen
    pendiente el pago?», una intersección que no se puede obtener combinando tres conteos (T9.9).
    """
    filas = run_query(
        CONTAR_POR_VALOR_Y_CABECERA,
        {
            "cod_form": cod_form,
            "username": username,
            "campo": campo,
            "valor": valor,
            "valor_desde": valor_desde,
            "valor_hasta": valor_hasta,
            "estado": estado,
            "anulado": None if anulado is None else ("SI" if anulado else "NO"),
            "finalizado": None if finalizado is None else ("SI" if finalizado else "NO"),
            "desde": desde,
            "hasta": hasta,
            **_parametros_de_filtros(filtros),
        },
        engine=engine,
    )
    return int(filas[0]["n"] or 0) if filas else 0


def listar_por_valor_y_cabecera(
    cod_form: int,
    username: str,
    campo: str,
    valor: str,
    *,
    valor_desde: datetime | None = None,
    valor_hasta: datetime | None = None,
    estado: str | None = None,
    anulado: bool | None = None,
    finalizado: bool | None = None,
    desde: date | None = None,
    hasta: date | None = None,
    limite: int = 20,
    filtros: Sequence[FiltroCampo] = (),
    engine: Engine | None = None,
) -> list[dict[str, Any]]:
    """Lista los registros cuyo atributo cumple la condición, cruzado con la cabecera (T9.6).

    Es el par de `contar_por_valor_y_cabecera` para cuando la pregunta es «¿**cuáles**?» y no
    «¿cuántos?»: devuelve `[{correlativo, valor, estado}]`, con el valor **mostrado** del campo y
    en orden de correlativo. Acepta los mismos filtros que el conteo (valor o rango de fechas del
    campo, más cabecera, más `filtros` sobre otros campos), así que las dos herramientas se
    comportan igual sobre los mismos datos.

    Se deduplica por correlativo: el detalle puede traer varias filas del mismo campo para un
    registro, y el `DISTINCT` del SQL solo elimina las que tienen el valor idéntico.
    """
    filas = run_query(
        LISTAR_POR_VALOR_Y_CABECERA,
        {
            "cod_form": cod_form,
            "username": username,
            "campo": campo,
            "valor": valor,
            "valor_desde": valor_desde,
            "valor_hasta": valor_hasta,
            "estado": estado,
            "anulado": None if anulado is None else ("SI" if anulado else "NO"),
            "finalizado": None if finalizado is None else ("SI" if finalizado else "NO"),
            "desde": desde,
            "hasta": hasta,
            "limite": max(1, int(limite)),
            **_parametros_de_filtros(filtros),
        },
        engine=engine,
    )
    vistos: set[str] = set()
    registros: list[dict[str, Any]] = []
    for fila in filas:
        correlativo = str(fila["correlativo"] or "").strip()
        if not correlativo or correlativo in vistos:
            continue
        vistos.add(correlativo)
        registros.append(
            {
                "correlativo": correlativo,
                # Valores **crudos**: el formateo según el tipo lo hace el intérprete de tipos
                # (`catalog.datatypes.interpretar`), no esta capa ni el SQL.
                "valor": fila["valor"],
                "mostrado": str(fila.get("mostrado") or "").strip(),
                "estado": str(fila["estado"] or "").strip(),
            }
        )
    return registros


# Par de valores de **un mismo registro** (T9.7): lo que necesitan las operaciones entre dos
# campos («la diferencia entre el importe y el importe neto de COM1000000221»), que hasta ahora no
# se podían responder —el agente leía los dos valores y, con razón, se negaba a restarlos—.
#
# Se pivota en SQL (una sola pasada al detalle) porque el detalle puede traer **varias filas del
# mismo campo** (RF-22) y elegir una en Python dependería del orden en que SQL Server devolviera
# las filas. Con `MAX(CASE WHEN …)` cada registro aporta un valor por campo, que es lo que el
# usuario ve en el formulario.
PARES_DE_CAMPOS = """
WITH cab AS (
    SELECT CodItem, Correlativo
    FROM dbo.UFN_FORMITEM(:cod_form, :username)
    WHERE (:estado IS NULL OR Estado = :estado)
      AND (:anulado IS NULL OR Anulado = :anulado)
      AND (:finalizado IS NULL OR Finalizado = :finalizado)
      AND (:desde IS NULL OR FechaRegistro >= :desde)
      AND (:hasta IS NULL OR FechaRegistro < DATEADD(DAY, 1, :hasta))
),
det AS (
    SELECT d.CodItem,
           MAX(CASE WHEN d.NombreCampo = :campo_a THEN d.Valor END) AS valor_a,
           MAX(CASE WHEN d.NombreCampo = :campo_b THEN d.Valor END) AS valor_b
    FROM dbo.UFN_FORMITEM_DETALLE(:cod_form, :username) d
    WHERE d.NombreCampo IN (:campo_a, :campo_b)
    GROUP BY d.CodItem
)
SELECT TOP (:limite) cab.Correlativo AS correlativo, det.valor_a AS valor_a, det.valor_b AS valor_b
FROM det
JOIN cab ON cab.CodItem = det.CodItem
WHERE (:correlativo IS NULL OR cab.Correlativo = :correlativo)
ORDER BY cab.Correlativo
"""


def leer_pares_de_campos(
    cod_form: int,
    username: str,
    campo_a: str,
    campo_b: str,
    *,
    correlativo: str | None = None,
    estado: str | None = None,
    anulado: bool | None = None,
    finalizado: bool | None = None,
    desde: date | None = None,
    hasta: date | None = None,
    limite: int = 1,
    engine: Engine | None = None,
) -> list[dict[str, Any]]:
    """Valores crudos de **dos campos del mismo registro** (T9.7).

    Devuelve `[{correlativo, valor_a, valor_b}]` **sin interpretar**: traducir a número o a fecha
    es cosa de `catalog.datatypes.interpretar`, que es donde vive esa regla (y así «sin dato»
    nunca se confunde con 0). Con `correlativo` se limita a ese registro; sin él, recorre los que
    cumplen los filtros de cabecera, que es lo que necesita el cálculo agregado.
    """
    filas = run_query(
        PARES_DE_CAMPOS,
        {
            "cod_form": cod_form,
            "username": username,
            "campo_a": campo_a,
            "campo_b": campo_b,
            "correlativo": correlativo,
            "estado": estado,
            "anulado": None if anulado is None else ("SI" if anulado else "NO"),
            "finalizado": None if finalizado is None else ("SI" if finalizado else "NO"),
            "desde": desde,
            "hasta": hasta,
            "limite": max(1, int(limite)),
        },
        engine=engine,
    )
    return [
        {
            "correlativo": str(fila["correlativo"] or "").strip(),
            "valor_a": fila["valor_a"],
            "valor_b": fila["valor_b"],
        }
        for fila in filas
    ]


def agrupar_por_valor(
    cod_form: int,
    username: str,
    campo: str,
    *,
    limite: int = 10,
    estado: str | None = None,
    anulado: bool | None = None,
    finalizado: bool | None = None,
    desde: date | None = None,
    hasta: date | None = None,
    filtros: Sequence[FiltroCampo] = (),
    engine: Engine | None = None,
) -> list[dict[str, Any]]:
    """Cuenta registros **agrupados** por el valor de un campo, de mayor a menor (D66).

    Responde «¿cuál es la contratista con más comprobantes rechazados?», «¿qué estado es el más
    habitual?» o «¿qué sección acumula más NO CUMPLE?». La agregación la hace SQL Server: el
    agente **no** cuenta nada, que es justo lo que fallaba cuando no existía esta consulta.

    Con `filtros` el ranking se restringe a los registros que cumplen hasta 3 condiciones sobre
    **otros** campos (T9.14) —«el tipo de moneda más usado **por el proveedor X**»—: sin ellos se
    usa el SQL de siempre, para no pagar el pivote cuando no hace falta.

    Devuelve `[{valor, registros}]` ordenado por número de registros descendente y, a igualdad,
    por valor; se queda con los `limite` primeros.
    """
    if len(filtros) > MAX_FILTROS:
        raise ValueError(f"Se admiten como máximo {MAX_FILTROS} filtros")

    parametros: dict[str, Any] = {
        "cod_form": cod_form,
        "username": username,
        "campo": campo,
        "limite": max(1, int(limite)),
        "estado": estado,
        "anulado": None if anulado is None else ("SI" if anulado else "NO"),
        "finalizado": None if finalizado is None else ("SI" if finalizado else "NO"),
        "desde": desde,
        "hasta": hasta,
    }
    if filtros:
        parametros.update(_parametros_de_filtros(filtros))
        sql = AGRUPAR_POR_VALOR_FILTRADO
    else:
        sql = AGRUPAR_POR_VALOR

    filas = run_query(sql, parametros, engine=engine)
    return [
        {"valor": str(fila["valor"] or "").strip(), "registros": int(fila["registros"] or 0)}
        for fila in filas
    ]


def agrupar_por_valor_numerico(
    cod_form: int,
    username: str,
    campo_grupo: str,
    campo_valor: str,
    *,
    operacion: str = "SUM",
    limite: int = 10,
    estado: str | None = None,
    anulado: bool | None = None,
    finalizado: bool | None = None,
    desde: date | None = None,
    hasta: date | None = None,
    filtros: Sequence[FiltroCampo] = (),
    engine: Engine | None = None,
) -> list[dict[str, Any]]:
    """Agrupa por un campo y **agrega otro numérico** dentro de cada grupo (T9.8).

    Es lo que responde «los 5 proveedores con mayor importe facturado en soles»: el ranking por
    **conteo** da otro orden (el que más comprobantes tiene puede ser el quinto por importe) y la
    suma sin agrupar no separa por proveedor.

    Devuelve `[{valor, resultado, registros}]` ordenado por el resultado, de mayor a menor. Solo
    entran los registros que tienen **los dos** campos con dato.
    """
    operacion_normalizada = operacion.strip().upper()
    if operacion_normalizada not in COLUMNAS_AGREGADAS:
        raise ValueError(f"Operación no permitida: {operacion!r}")
    if len(filtros) > MAX_FILTROS:
        raise ValueError(f"Se admiten como máximo {MAX_FILTROS} filtros")

    parametros: dict[str, Any] = {
        "cod_form": cod_form,
        "username": username,
        "campo_grupo": campo_grupo,
        "campo_valor": campo_valor,
        "limite": max(1, int(limite)),
        "estado": estado,
        "anulado": None if anulado is None else ("SI" if anulado else "NO"),
        "finalizado": None if finalizado is None else ("SI" if finalizado else "NO"),
        "desde": desde,
        "hasta": hasta,
    }
    # Los huecos se rellenan con NULL: el `WHERE` los ignora y el SQL sigue siendo estático.
    for indice in range(1, MAX_FILTROS + 1):
        filtro = filtros[indice - 1] if indice <= len(filtros) else None
        parametros[f"f{indice}_campo"] = filtro.campo if filtro else None
        parametros[f"f{indice}_valor"] = filtro.valor if filtro else None

    filas = run_query(AGRUPAR_POR_VALOR_NUMERICO, parametros, engine=engine)
    columna = COLUMNAS_AGREGADAS[operacion_normalizada]
    return [
        {
            "valor": str(fila["valor"] or "").strip(),
            "resultado": Decimal(str(fila[columna])) if fila[columna] is not None else None,
            "registros": int(fila["registros"] or 0),
        }
        for fila in filas
    ]


def extremo_numerico(
    cod_form: int,
    username: str,
    campo: str,
    *,
    direccion: str = "MAX",
    filtros: Sequence[FiltroCampo] = (),
    desde: date | None = None,
    hasta: date | None = None,
    limite: int = 1,
    engine: Engine | None = None,
) -> list[ExtremoNumerico]:
    """Devuelve los registros con el valor más alto (o más bajo) de un campo numérico.

    `filtros` compara por **código o valor mostrado** (RF-20) sobre otros campos del mismo
    registro, en una sola pasada al detalle. Máximo `MAX_FILTROS` filtros: el SQL es
    estático y no se concatena nunca (RF-2).
    """
    direccion_normalizada = direccion.strip().upper()
    if direccion_normalizada not in DIRECCIONES:
        raise ValueError(f"Dirección no permitida: {direccion!r} (usa MAX o MIN)")
    if len(filtros) > MAX_FILTROS:
        raise ValueError(f"Se admiten como máximo {MAX_FILTROS} filtros")

    parametros: dict[str, Any] = {
        "cod_form": cod_form,
        "username": username,
        "campo": campo,
        "direccion": direccion_normalizada,
        "desde": desde,
        "hasta": hasta,
        "limite": max(1, limite),
    }
    for indice in range(1, MAX_FILTROS + 1):
        filtro = filtros[indice - 1] if indice <= len(filtros) else None
        parametros[f"f{indice}_campo"] = filtro.campo if filtro else None
        parametros[f"f{indice}_valor"] = filtro.valor if filtro else None

    resultado: list[ExtremoNumerico] = []
    for fila in run_query(EXTREMO_NUMERICO, parametros, engine=engine):
        crudo = fila.get("valor")
        aplicados = tuple(
            (filtro.campo, fila.get(f"f{indice}_mostrado"))
            for indice, filtro in enumerate(filtros, start=1)
        )
        resultado.append(
            ExtremoNumerico(
                correlativo=str(fila["correlativo"] or ""),
                valor=Decimal(str(crudo)) if crudo is not None else None,
                valor_mostrado=(str(fila["valor_mostrado"]).strip() or None)
                if fila.get("valor_mostrado") is not None
                else None,
                filtros=aplicados,
            )
        )
    return resultado
