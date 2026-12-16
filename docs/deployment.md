# Deployment

Mira ships as two container images, `api` and `web`, plus PostgreSQL. Docker Compose runs
the whole system on one machine, with an optional self-hosted Langfuse stack for traces.

## Docker Compose

```bash
python3 scripts/bootstrap_env.py              # generates secrets into .env
# add OPENROUTER_API_KEY (or ANTHROPIC_API_KEY) to .env
docker compose up --build                     # with Langfuse tracing
COMPOSE_PROFILES= docker compose up --build   # without tracing
```

| Service | Image | Port (host) | Notes |
|---|---|---|---|
| `web` | `web/Dockerfile` (Next.js standalone, Node 22 Alpine) | `127.0.0.1:3100` | Runs as a non-root user, health-checked |
| `api` | `backend/Dockerfile` (Python 3.12 slim, uv) | `127.0.0.1:8123` | Runs as a non-root user, waits for the database |
| `app-db` | PostgreSQL 17 | `127.0.0.1:5433` | Data in the `mira_db_data` volume |
| Langfuse | `infra/langfuse/compose.yaml` | `127.0.0.1:3200` | Only with the `tracing` profile |

Every port is bound to `127.0.0.1`, so nothing is exposed to the network by default. The
dataset is mounted read-only into the API container. Each service has a memory limit sized
for a small host.

### Health

| Endpoint | Meaning |
|---|---|
| `GET /health` | The API process is up. Used by the container health check. |
| `GET /ready` | Catalogue size, whether durable state (PostgreSQL) is in use, and whether tracing is on. |

## Production checklist

Set `MIRA_ENV=prod`. The API then refuses to start unless the session secret, internal
token and secure cookies are configured. Beyond that:

- Serve the web tier over HTTPS behind a reverse proxy, and set `MIRA_COOKIE_SECURE=true`.
- Generate fresh values for `MIRA_SESSION_SECRET`, `MIRA_INTERNAL_TOKEN` and both staff
  passwords, and keep them in a secret store rather than a file.
- Keep the API on a private network. Only the web server should reach it.
- Use a managed PostgreSQL with backups. The schema is applied idempotently at startup.
- Leave `MIRA_TODAY` unset so quotes use the real date in Sri Lanka.
- Keep `COPILOTKIT_TELEMETRY_DISABLED=true`.
- Run the `End-to-end` workflow and the evaluation suite against the release candidate.

## Continuous integration

`.github/workflows/ci.yml` runs on every push and pull request: backend lint, formatting,
strict types and tests against PostgreSQL 17; web lint, type checks and the production
build; and a build of both Docker images. `.github/workflows/e2e.yml` runs the browser
journeys on demand. Dependabot opens weekly grouped updates for Python and npm, and monthly
updates for Actions and base images.
