# Installation model

Kxmeleon ERP is installed **once per organisation** (ADR 0002). One installation means
one PostgreSQL database, one set of object-storage buckets, one Redis and one set of
secrets, serving exactly one company.

## What an installation consists of

| Service | Purpose | Development (docker-compose.dev.yml) |
|---|---|---|
| `app` | FastAPI web app (Uvicorn) | `localhost:8000` |
| `worker` | Celery worker (mail, scans, reports, scheduled jobs) | — |
| `beat` | Celery beat scheduler, run inside `worker` (`--beat`) | — |
| `migrate` | One-shot `alembic upgrade head` as `kx_migrator`, then `kx ensure-storage`; runs before `app` | — |
| `db` | PostgreSQL 16 | `localhost:5432` |
| `redis` | Celery broker, cache, WebSocket fan-out | `localhost:6379` |
| `minio` | S3-compatible object storage (Chainguard's free image; Docker Hub's was withdrawn) | API `localhost:9000`, console `localhost:9001` |
| `clamav` | Virus scanning for uploads | `localhost:3310` |
| `mailpit` | Development-only SMTP catcher | SMTP `localhost:1025`, UI `localhost:8025` |

In production, any S3-compatible store and any SMTP provider can be used. Mailpit is
never deployed.

## Secrets and configuration

All configuration comes from environment variables prefixed `KX_` (see `.env.example`).
Required secrets:

- `KX_SECRET_KEY`: signs session and CSRF tokens.
- `KX_ENCRYPTION_KEY`: encrypts secrets stored in the database, such as the SMTP password.
- `KX_DATABASE_URL`: `kx_app` credentials.
- `KX_MIGRATOR_DATABASE_URL`: `kx_migrator` credentials.
- `KX_S3_ENDPOINT_URL`, `KX_S3_ACCESS_KEY`, `KX_S3_SECRET_KEY` and the two bucket names
  (`KX_S3_QUARANTINE_BUCKET`, `KX_S3_CLEAN_BUCKET`, default `kx-quarantine` and
  `kx-clean`). Both buckets must be private.
- `KX_SCANNER=clamd` with `KX_CLAMD_HOST` and `KX_CLAMD_PORT`. The app refuses to start
  in production with any other scanner. Uploads stay "awaiting scan" until ClamAV is
  reachable; nothing is served unscanned (ADR 0016).
- A Celery worker **and beat** process: beat sweeps pending scans every 30 seconds and runs
  the retention job nightly at 02:00 UTC (`celery -A app.worker worker --beat`).

Generate keys with `uv run kx generate-key`. Losing `KX_ENCRYPTION_KEY` means the SMTP
password must be re-entered. No business data is encrypted with it.

## First run

1. `docker compose up` (locally `.env` points Compose at `docker-compose.dev.yml`). The `migrate` service creates the schema, and the app starts in
   **uninstalled** mode.
2. The app log prints a one-time **setup code** (`setup_code` in the JSON log line). To
   get a fresh one, run `docker compose exec app kx setup-token`. Each code is valid for
   60 minutes; issuing a new one, or restarting the app, invalidates the old one. If that
   happens part-way through, the wizard asks for the new code and carries on.
3. Open `http://localhost:8000/setup`. Every other page redirects there until setup is
   complete.
4. **Step 1: Organisation.** Legal name, trading name, RC number, TIN, address,
   timezone (default Africa/Lagos), base currency (NGN) and fiscal year start.
5. **Step 2: Super admin.** Name and work email. You choose your own password
   (Argon2id) and enrol TOTP MFA. There is never a default password.
6. **Step 3: Mail (SMTP).** Host, port, security (STARTTLS, SSL/TLS or none for local
   relays only), username, password, from name and address, and reply-to. "Send test
   email" must succeed before it is saved. This step can be skipped and done later
   under *Settings → Mail*, but invitations and password resets cannot be sent until it
   is done.
7. Finishing the wizard consumes the token, writes the first audit entries, and locks
   `/setup` permanently.

## Deploying on Coolify

Coolify's default Docker Compose location, **docker-compose.yml**, is the production file.
If the resource was created earlier with another location, set it back to
`docker-compose.yml`. Development uses `docker-compose.dev.yml`.

- **Every setting is an ordinary variable** you set and edit in the resource's
  Environment Variables: `KX_SECRET_KEY` (48+ random characters), `KX_ENCRYPTION_KEY`
  (a Fernet key from `uv run kx generate-key --fernet`; keep a copy, or secrets stored
  in the database can't be read), `POSTGRES_PASSWORD`, `KX_APP_DB_PASSWORD`,
  `KX_MIGRATOR_DB_PASSWORD`, `MINIO_ROOT_USER` and `MINIO_ROOT_PASSWORD` (letters and
  digits only), and optionally `KX_BASE_URL` and `KX_TIMEZONE`. The deploy stops with a
  clear message if a required one is missing. Nothing secret is in the repository.
- **Postgres reads its passwords once**, when its volume is first created. To change
  them afterwards, change them in Postgres as well, or start again with an empty volume.
- **Domain.** Set the `app` service's Domains in Coolify to
  `https://erp.sherpackage.com:8000`: the `:8000` tells Coolify which container port to
  route to. `KX_BASE_URL` is an ordinary, editable variable that must be exactly the
  address people open (`https://erp.sherpackage.com`, no port, no trailing slash). Only `app` is exposed; the database, Redis,
  MinIO and ClamAV stay on the internal network.
- **Mail** is set in the app (Administration → Mail) after setup. Mailpit isn't deployed.
- **First start.** ClamAV downloads its signatures on first start (a few minutes);
  uploads wait as "awaiting scan" until it's ready. Then get a setup code with
  `kx setup-token` from the app container's terminal and open `/setup`.
- **Use a fresh database.** The app refuses to start if the database holds a permission
  the code no longer declares (for example after a permission was renamed).

## Super admin

- The super admin is a protected system role. It holds every permission, including
  `system.*` settings (mail, storage, security policy, AI opt-in).
- There must always be at least one active super admin. The last one cannot be
  suspended, demoted or deleted.
- MFA is mandatory. Every action is audited like any other user's.
- Super admins invite other staff, who receive a single-use invitation email and set
  their own passwords.

## Upgrades

Pull the new image and run `docker compose up -d`. `migrate` runs before `app`, and
migrations must be safe to run unattended. Back up the database and buckets first.
