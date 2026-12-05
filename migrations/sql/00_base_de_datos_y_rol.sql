-- ============================================================================
--  FormuFacil Chatbot - 00_base_de_datos_y_rol.sql
--  Crea el ROL de la aplicacion y su BASE DE DATOS en PostgreSQL.
--
--  IMPORTANTE: se ejecuta conectado a la base de mantenimiento `postgres`, con
--  un usuario que pueda crear roles y bases (superusuario o rol con CREATEDB y
--  CREATEROLE):
--
--      psql -h <host> -U postgres -d postgres -f 00_base_de_datos_y_rol.sql
--
--  Parametros (opcionales; por defecto `chatbot` en los dos):
--      -v rol=<nombre>        rol de la aplicacion
--      -v db=<nombre>         base de datos
--      -v clave=<contrasena>  si falta y hay que crear el rol, se PIDE por consola
--      -v reasignar=si        cambia la contrasena aunque el rol ya exista
--
--  Es CONSERVADOR a proposito: si el rol ya existe NO le cambia la contrasena
--  (volver a ejecutar este script en produccion no puede dejar a la aplicacion sin
--  poder conectar). Para cambiarla hay que pedirlo con `-v reasignar=si`.
--  Es idempotente: repetirlo no hace nada nuevo.
--  Despues de esto hay que aplicar 01_esquema.sql CONECTADO A LA BASE NUEVA.
-- ============================================================================

\set ON_ERROR_STOP on

\if :{?rol}
\else
  \set rol chatbot
\endif

\if :{?db}
\else
  \set db chatbot
\endif

-- --- Rol de la aplicacion ---------------------------------------------------
-- LOGIN (la aplicacion se conecta con el) y sin atributos de administracion.

SELECT EXISTS (
    SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = :'rol'
) AS rol_existe
\gset

\if :rol_existe
    \echo 'El rol ya existe: se deja como esta (no se toca su contrasena).'
    \if :{?reasignar}
        \if :{?clave}
        \else
            \prompt 'Nueva contrasena para el rol de la aplicacion: ' clave
        \endif
        SELECT format('ALTER ROLE %I WITH LOGIN PASSWORD %L', :'rol', :'clave')
        \gexec
        \echo 'Contrasena del rol actualizada (lo has pedido con reasignar=si).'
    \endif
\else
    \if :{?clave}
    \else
        \prompt 'Contrasena para el rol de la aplicacion: ' clave
    \endif
    SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', :'rol', :'clave')
    \gexec
    \echo 'Rol creado.'
\endif

-- --- Base de datos ----------------------------------------------------------
-- El rol es el DUENO de la base. Desde PostgreSQL 15 el esquema `public` de una
-- base pertenece a su dueno, asi que el rol puede crear las tablas de
-- 01_esquema.sql sin ningun GRANT adicional (comprobado con un rol sin
-- privilegios de superusuario sobre PostgreSQL 17).
SELECT format('CREATE DATABASE %I OWNER %I ENCODING ''UTF8''', :'db', :'rol')
WHERE NOT EXISTS (SELECT 1 FROM pg_catalog.pg_database WHERE datname = :'db')
\gexec

-- --- Registro de lo hecho ---------------------------------------------------
\echo ''
\echo 'Listo. Rol y base de datos disponibles.'
\echo 'Siguiente paso: aplicar el esquema DENTRO de la base nueva:'
\echo ''
\echo '    psql -h <host> -U <rol> -d <db> -f 01_esquema.sql'
\echo ''
