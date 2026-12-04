# VPS Deployment — Docker Compose

## Status and scope

This deployment configuration is prepared for one Docker Compose VPS and one
HTTPS hostname. It has not been built or started because Docker is unavailable
in the development environment. The backend/database integration suite also
requires a separate test database and must be run before production use.

This is not a declaration that MessageMind AI is feature-complete. The inbox,
message detail, action-state, and VIP APIs/UI; Phase 2 frozen datasets; Phase 3
evaluation; Phase 5 personalization; and Phase 6 policy review remain
incomplete. Real OAuth account state and Gmail synchronization must be
verified before syncing mailbox data.

## Included runtime

- Caddy terminates HTTPS and obtains/renews certificates for `APP_DOMAIN`.
- Caddy serves the React frontend and reverse-proxies API traffic on the same
  host, preserving the short-lived, secure, same-origin browser session.
- FastAPI runs as a non-root user and is not published directly to the host.
- PostgreSQL/pgvector is reachable only by the app network and on host loopback
  port 5432 for local administration.
- PostgreSQL data and Caddy certificate state use named Docker volumes.
- No migration runs automatically at container startup.

## Before starting on the VPS

1. Choose a VPS with Docker Engine and Docker Compose v2. Point the hostname's
   DNS A/AAAA records to the VPS and allow inbound TCP ports 80 and 443. UDP
   443 is optional but enables HTTP/3.
2. Keep the existing `.env` file. Do not overwrite it. Use [`.env.example`](../.env.example)
   as a list of variable names and add `APP_DOMAIN` to the existing ignored
   `.env`. Set a strong database password, Google OAuth client ID and secret,
   and a valid Fernet key. Generate a Fernet key locally with
   `.\backend\.venv\Scripts\python.exe -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`
   and paste it directly into the VPS `.env`; do not share the value. Do not
   commit or share the `.env`.
3. In Google Cloud Console, register exactly
   `https://<APP_DOMAIN>/oauth/google/callback` as an authorized redirect URI
   and retain only the `gmail.readonly` OAuth scope. Compose sets the matching
   application origin, callback URI, and Secure cookie setting from
   `APP_DOMAIN`.
4. Arrange encrypted, access-restricted PostgreSQL backups before storing real
   email data. Do not expose port 5432 publicly.
5. Inspect the database before applying SQL. This repository has no migration
   ledger. On a new empty volume, apply migrations 001 through 004 once in
   order. On any non-empty/existing database, compare the live schema with each
   migration first and stop if the state is unexpected. Never rerun migration
   001 on a populated database. Migration 005 is intentionally not applied by
   this stack; the classification worker remains paused until it is separately
   reviewed and approved.

## Configuration and launch

From the repository root, first validate Compose without printing its resolved
configuration (which contains secrets):

```powershell
docker compose config --quiet
```

Start only PostgreSQL while performing the documented schema preflight and
approved one-time migrations:

```powershell
docker compose up -d db
docker compose ps db
```

Do not use `docker compose down -v`, `docker volume rm`, or another volume
deletion command. After database schema and encrypted backup readiness are
confirmed, build and start the application:

```powershell
docker compose up --build -d
docker compose ps
```

Verify service health without dumping environment variables or database
contents:

```powershell
$appDomain = Read-Host "Enter the public hostname (without https://)"
Invoke-WebRequest -Uri "https://$appDomain/health"
Invoke-WebRequest -Uri "https://$appDomain/health/database"
```

Open `https://<APP_DOMAIN>/settings`, start OAuth in that browser, and verify
the authenticated connection/sync status. The OAuth callback, secure cookie,
and frontend must use the same hostname. Do not run a real sync until Phase 0
is cleared. Then queue sync from Settings and monitor its sanitized status.

## Rollback and current limitations

Application containers can be replaced without deleting the database volume.
Do not roll back or reapply SQL blindly; migrations 001–004 do not have a
central ledger, and migration 005 remains separately gated. Preserve the
PostgreSQL and Caddy named volumes during application rollback.

The public hostname, Google Cloud redirect registration, encrypted backup
process, database schema, live OAuth state, and real Gmail sync all require
verification in the VPS environment. No deployment, migration, or Gmail API
request was performed while preparing this configuration.
