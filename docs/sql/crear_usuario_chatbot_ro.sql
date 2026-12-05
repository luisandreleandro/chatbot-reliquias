-- =============================================================================
-- Usuario SQL de solo lectura para el chatbot (T2.4)
-- =============================================================================
-- Objetivo: que el bot NO pueda escribir nunca, aunque tenga un fallo o sufra una inyección.
-- Es defensa en profundidad: la aplicación ya valida que solo se envíen consultas SELECT/WITH.
--
-- Ejecutar como administrador de la base (DBA). Sustituir la contraseña por una generada
-- en el gestor de secretos; NO versionarla ni pegarla en el chat.
-- =============================================================================

USE BDCHK_FORMUFACIL;
GO

-- 1) Login + usuario en la base.
CREATE LOGIN checklist_ro WITH PASSWORD = 'Checklist2026$', CHECK_POLICY = ON;
GO
CREATE USER checklist_ro FOR LOGIN checklist_ro;
GO

-- 2) Solo lectura sobre lo estrictamente necesario.
--    Funciones y tablas de metadatos que usa el bot.
--    `UFN_REMOVESPECIALCHARS` NO se otorga: el bot no la llama (no aparece en `app/`) y el
--    `DENY EXECUTE ON SCHEMA::dbo` de más abajo gana al GRANT en SQL Server, así que un
--    `GRANT ALL` ahí solo daría una falsa sensación de permiso sobre una función con nombre
--    de escritura.
GRANT SELECT ON dbo.UFN_FORMITEM           TO checklist_ro;
GRANT SELECT ON dbo.UFN_FORMITEM_DETALLE   TO checklist_ro;

-- Puerta de acceso (cUsaChatbot) y catálogo de formularios.
GRANT SELECT ON dbo.USUARIO            TO checklist_ro;
GRANT SELECT ON dbo.USUARIOFORMULARIO  TO checklist_ro;
GRANT SELECT ON dbo.FORMULARIO         TO checklist_ro;

-- 3) Bloqueo explícito de escritura (aunque algún GRANT la habilitara por rol).
DENY INSERT, UPDATE, DELETE, EXECUTE ON SCHEMA::dbo TO checklist_ro;
GO

-- =============================================================================
-- Checklist de verificación (ejecutar y comprobar los resultados esperados)
-- =============================================================================
-- [ ] El login existe y está habilitado:
--       SELECT name, is_disabled FROM sys.server_principals WHERE name = 'chatbot_ro';
--     Esperado: is_disabled = 0

-- [ ] No pertenece a roles con escritura:
--       SELECT r.name FROM sys.database_role_members m
--       JOIN sys.database_principals r ON r.principal_id = m.role_principal_id
--       JOIN sys.database_principals u ON u.principal_id = m.member_principal_id
--       WHERE u.name = 'chatbot_ro';
--     Esperado: sin filas (ningún rol; los permisos son explícitos)

-- [ ] Las funciones se pueden leer:
--       EXECUTE AS USER = 'chatbot_ro';
--       SELECT TOP (1) * FROM dbo.UFN_FORMITEM(1121, 'usuario.de.prueba@dominio');
--       REVERT;
--     Esperado: 0 filas (sin acceso) o filas del usuario, nunca un error de permisos

-- [ ] La escritura falla:
--       EXECUTE AS USER = 'chatbot_ro';
--       UPDATE dbo.FORMITEM SET cCodEstado = 'X' WHERE 1 = 0;
--       REVERT;
--     Esperado: error "The UPDATE permission was denied"

-- [ ] La conexión desde el bot funciona:
--       DATABASE_CHK_URL=mssql+pyodbc://chatbot_ro:<secreto>@<host>:1433/BDCHK_FORMUFACIL
--             ?driver=ODBC+Driver+18+for+SQL+Server&encrypt=yes&TrustServerCertificate=yes
--       poetry run python -m scripts.check_db
--     Esperado: conexión OK y filas de CHV0000000001

-- [ ] La aplicación rechaza DML antes de enviarlo (no depende del permiso):
--       poetry run pytest tests/security -q
