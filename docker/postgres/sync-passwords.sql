-- Run on every start (see entrypoint.sh): the passwords in the environment are the
-- source of truth, so changing one in Coolify takes effect on the next deploy.
-- Postgres itself only reads them when the data volume is first created.
-- A blank variable is skipped: it never clears a password.
SELECT format('ALTER ROLE postgres PASSWORD %L', :'postgres_password')
WHERE :'postgres_password' <> '' \gexec

SELECT format('ALTER ROLE kx_app PASSWORD %L', :'app_password')
WHERE :'app_password' <> '' AND EXISTS (SELECT FROM pg_roles WHERE rolname = 'kx_app') \gexec

SELECT format('ALTER ROLE kx_migrator PASSWORD %L', :'migrator_password')
WHERE :'migrator_password' <> '' AND EXISTS (SELECT FROM pg_roles WHERE rolname = 'kx_migrator') \gexec
