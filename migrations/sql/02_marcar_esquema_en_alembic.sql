-- ============================================================================
--  FormuFacil Chatbot - 02_marcar_esquema_en_alembic.sql
--  Marca el esquema como ya aplicado para que Alembic no lo cree por segunda vez.
--
--  CUANDO HACE FALTA
--      Solo si se aprovisiono la base con 01_esquema.sql (SQL puro) y despues se
--      va a arrancar el bot con las migraciones activadas (RUN_MIGRATIONS=true, el
--      valor por defecto del docker-compose). Sin este paso, `alembic upgrade head`
--      intenta ejecutar 0001 y falla con "relation \"conversacion\" already exists".
--
--      Si el esquema se creo con `alembic upgrade head`, NO hay que ejecutar esto:
--      Alembic ya dejo su tabla.
--
--  COMO SE USA
--      psql -v ON_ERROR_STOP=1 -f 02_marcar_esquema_en_alembic.sql
--
--  Que apunta a la revision `0003`, que es la ultima de `migrations/versions/` y
--  la que corresponde a lo que crea 01_esquema.sql. **Cuando se anada una 0004,
--  hay que actualizar el literal de abajo** si `01_esquema.sql` tambien incorpora
--  sus objetos: lo que se marca es el estado del esquema en el momento del
--  aprovisionamiento, no una constante.
-- ============================================================================

\set ON_ERROR_STOP on

BEGIN;

CREATE TABLE IF NOT EXISTS alembic_version (
    version_num VARCHAR(32) NOT NULL,
    CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)
);

-- Solo si la tabla esta vacia: si Alembic ya tiene su version apuntada, esa manda.
INSERT INTO alembic_version (version_num)
SELECT '0003'
WHERE NOT EXISTS (SELECT 1 FROM alembic_version);

COMMIT;

SELECT version_num AS version_de_alembic FROM alembic_version;
