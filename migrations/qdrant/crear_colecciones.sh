#!/bin/sh
# ============================================================================
#  FormuFacil Chatbot - crear_colecciones.sh
#  Aprovisiona en Qdrant las dos colecciones que usa el bot.
#
#  HACE FALTA?  No es obligatorio: el bot crea cada coleccion la primera vez que
#  la necesita (`app/vector/qdrant.asegurar_coleccion`) y `tasks.ps1 indexar-
#  catalogo` crea la del catalogo. Este script sirve para APROVISIONAR DE ANTEMANO
#  y, sobre todo, para crear los INDICES DE PAYLOAD, que el codigo no crea y que
#  aceleran los filtros (por usuario en la memoria, por formulario en el catalogo).
#
#  USO
#      QDRANT_URL=http://127.0.0.1:6333 ./crear_colecciones.sh
#      QDRANT_URL=https://qdrant.interno:6333 QDRANT_API_KEY=... ./crear_colecciones.sh
#      DIMENSION=1536 (por defecto; DEBE coincidir con EMBEDDINGS_VECTOR_SIZE)
#
#  Es SEGURO repetirlo: si una coleccion ya existe, no la toca, pero comprueba su
#  dimension y falla si no coincide. Qdrant NO admite vectores de otro tamano y un
#  desajuste hace que todas las indexaciones y busquedas devuelvan 400, con el
#  indice vectorial inservible y sin ningun sintoma visible (paso de verdad).
#
#  Requiere `curl`. No requiere `jq` (se parsea con grep/sed).
# ============================================================================
set -eu

QDRANT_URL="${QDRANT_URL:-http://127.0.0.1:6333}"
DIMENSION="${DIMENSION:-1536}"
API_KEY="${QDRANT_API_KEY:-}"

if [ -n "$API_KEY" ]; then
    AUTH="api-key: $API_KEY"
else
    AUTH="X-No-Auth: sin-clave"
fi

# --- utilidades --------------------------------------------------------------

api_get() {
    curl -fsS -H "$AUTH" "$QDRANT_URL/collections/$1"
}

existe() {
    api_get "$1" >/dev/null 2>&1
}

dimension_actual() {
    api_get "$1" | grep -o '"size":[0-9]*' | head -n 1 | cut -d: -f2
}

crear_coleccion() {
    nombre="$1"
    if existe "$nombre"; then
        actual="$(dimension_actual "$nombre")"
        if [ "$actual" != "$DIMENSION" ]; then
            echo "ERROR: la coleccion '$nombre' tiene $actual dimensiones y se esperaban $DIMENSION." >&2
            echo "       Qdrant no permite cambiar el tamano: hay que recrearla (perdiendo el" >&2
            echo "       indice, que se reconstruye reindexando) o ajustar EMBEDDINGS_VECTOR_SIZE." >&2
            exit 1
        fi
        echo "  [=] $nombre ya existe ($actual dimensiones)"
    else
        # Qdrant devuelve error si la coleccion ya existe, por eso se comprueba antes.
        curl -fsS -X PUT -H "$AUTH" -H "Content-Type: application/json" \
            -d "{\"vectors\":{\"size\":$DIMENSION,\"distance\":\"Cosine\"}}" \
            "$QDRANT_URL/collections/$nombre" >/dev/null
        echo "  [+] $nombre creada ($DIMENSION dimensiones, distancia coseno)"
    fi
}

crear_indice() {
    # Idempotente: repetirlo no falla ni reindexa nada.
    curl -fsS -X PUT -H "$AUTH" -H "Content-Type: application/json" \
        -d "{\"field_name\":\"$2\",\"field_schema\":\"$3\"}" \
        "$QDRANT_URL/collections/$1/index" >/dev/null
    echo "  [i] $1: indice de payload en '$2' ($3)"
}

# --- comprobacion previa -----------------------------------------------------

echo "Qdrant: $QDRANT_URL"
if ! curl -fsS -H "$AUTH" "$QDRANT_URL/collections" >/dev/null 2>&1; then
    echo "ERROR: Qdrant no responde en $QDRANT_URL." >&2
    echo "       Si el servicio pide API key, exporta QDRANT_API_KEY." >&2
    exit 1
fi

# --- colecciones -------------------------------------------------------------

echo "Colecciones:"
# Memoria de largo plazo (una coleccion para todos: el filtro por usuario va en el payload).
crear_coleccion "memoria_usuario"
# Catalogo semantico de campos (una coleccion para todos los formularios).
crear_coleccion "catalogo_campos"

echo "Indices de payload:"
# TODA consulta de memoria filtra por username (RF-24).
crear_indice "memoria_usuario" "username" "keyword"
# Toda busqueda del catalogo filtra por los formularios habilitados del usuario.
crear_indice "catalogo_campos" "cod_form" "integer"
crear_indice "catalogo_campos" "nombre_campo" "keyword"

echo ""
echo "Listo."
echo "Siguiente paso (con el bot configurado contra el SQL Server real):"
echo "    python -m poetry run python -m scripts.indexar_catalogo    # o: .\\tasks.ps1 indexar-catalogo"
echo ""
