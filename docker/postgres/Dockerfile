# Postgres with the role and database scripts baked in, for hosts (such as Coolify)
# where bind-mounting single files from the repository is unreliable. On every start
# it re-applies the role passwords from the environment (entrypoint.sh).
FROM postgres:16-alpine
COPY --chmod=755 init/01-init.sh /docker-entrypoint-initdb.d/01-init.sh
COPY roles.sql database.sql /docker-entrypoint-initdb.d/sql/
COPY sync-passwords.sql /usr/local/share/kx/sync-passwords.sql
COPY --chmod=755 entrypoint.sh /usr/local/bin/kx-entrypoint.sh
ENTRYPOINT ["kx-entrypoint.sh"]
CMD ["postgres"]
