# Postgres with the role and database scripts baked in, for hosts (such as Coolify)
# where bind-mounting single files from the repository is unreliable.
FROM postgres:16-alpine
COPY --chmod=755 init/01-init.sh /docker-entrypoint-initdb.d/01-init.sh
COPY roles.sql database.sql /docker-entrypoint-initdb.d/sql/
