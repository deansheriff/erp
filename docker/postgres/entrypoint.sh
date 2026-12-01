#!/usr/bin/env bash
# Starts Postgres through the official entrypoint and, once the real server is up,
# re-applies the role passwords from the environment (sync-passwords.sql). The marker
# file tells the healthcheck the passwords are in place.
set -Eeo pipefail

rm -f /tmp/kx-passwords-synced
(
  # 127.0.0.1: the first-boot init server listens on the socket only, so this waits
  # for the real server.
  until pg_isready -h 127.0.0.1 -U postgres -q; do sleep 1; done
  if psql -v ON_ERROR_STOP=1 -U postgres -d postgres -q \
      -v postgres_password="$POSTGRES_PASSWORD" \
      -v app_password="$KX_APP_DB_PASSWORD" \
      -v migrator_password="$KX_MIGRATOR_DB_PASSWORD" \
      -f /usr/local/share/kx/sync-passwords.sql; then
    touch /tmp/kx-passwords-synced
    echo "kx: role passwords applied from the environment"
  else
    echo "kx: could not apply role passwords" >&2
  fi
) &

exec docker-entrypoint.sh "$@"
