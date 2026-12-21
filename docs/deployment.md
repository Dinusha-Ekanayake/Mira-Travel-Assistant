# Deployment

Mira ships as two container images, `api` and `web`, plus PostgreSQL. Docker Compose runs
the whole system on one machine, with an optional self-hosted Langfuse stack for traces.
Day-to-day running (health checks, logs, backups, secret rotation, upgrades) is covered
in [operations.md](operations.md).

## Docker Compose

```bash
python3 scripts/bootstrap_env.py              # generates secrets into .env
# add OPENROUTER_API_KEY (or ANTHROPIC_API_KEY) to .env
docker compose up --build                     # with Langfuse tracing
COMPOSE_PROFILES= docker compose up --build   # without tracing
```

`make up`, `make up-lite` and `make down` run the same commands.

| Service | Image | Port (host) | Notes |
|---|---|---|---|
| `web` | `web/Dockerfile` (Next.js standalone, Node 22 Alpine) | `127.0.0.1:3100` | Runs as a non-root user, health-checked, starts after the API is healthy |
| `api` | `backend/Dockerfile` (Python 3.12 slim, uv) | `127.0.0.1:8123` | Runs as a non-root user (uid 10001), health-checked, waits for the database |
| `app-db` | PostgreSQL 17 | `127.0.0.1:5433` | Data in the `mira_db_data` volume |
| Langfuse | `infra/langfuse/compose.yaml` | `127.0.0.1:3200` | Only with the `tracing` profile |
| `eval` | `backend/Dockerfile`, target `eval` | none | Only on demand: `make eval` (calls the model and costs money) |

Every port is bound to `127.0.0.1`, so nothing is exposed to the network by default. The
dataset is mounted read-only into the API container. Each service has a memory limit
sized for a small host (`app-db` 384 MB, `api` 768 MB, `web` 512 MB).

Compose builds `MIRA_DATABASE_URL` for the API from `MIRA_DB_PASSWORD`, so the stack
always runs with durable state. `MIRA_ENV` defaults to `dev`, and `MIRA_TODAY` to the
real date, unless `.env` sets them. `.env.example` sets `MIRA_TODAY=2026-11-19` for
reproducible quotes, which production must not use.

### Health

| Endpoint | Meaning |
|---|---|
| `GET /health` | The API process is up. Used by the container health check. |
| `GET /ready` | With the internal token: number of published pages, whether durable state (PostgreSQL) is in use, and whether tracing is on. Without it: only `{"status": "ready"}`. |

Details, including the container health-check timings, are in
[operations.md](operations.md#health-checks).

## Production checklist

Set `MIRA_ENV=prod`. The API then refuses to start unless the session secret, internal
token, staff passwords, database, secure cookies and real date are configured (see
[configuration](configuration.md#production-rules) for each rule). Beyond that:

- Serve the web tier over HTTPS behind a reverse proxy, and set `MIRA_COOKIE_SECURE=true`.
- If the proxy appends the client address to `X-Forwarded-For`, set
  `MIRA_TRUST_PROXY=true` on the web server so per-address rate limits work. Leave it
  `false` otherwise.
- Generate fresh values for `MIRA_SESSION_SECRET`, `MIRA_INTERNAL_TOKEN` and both staff
  passwords, and keep them in a secret store rather than a file.
- Keep the API on a private network. Only the web server should reach it.
- Use a managed PostgreSQL with backups, or back up `app-db` yourself
  ([operations](operations.md#backups)). The schema is applied idempotently at startup.
- Leave `MIRA_TODAY` unset so quotes use the real date in Sri Lanka.
- Keep `COPILOTKIT_TELEMETRY_DISABLED=true`.
- Run more than one API process only if per-process rate limits are acceptable
  ([operations](operations.md#running-more-than-one-api-process)).
- Run the `End-to-end` workflow and the evaluation suite against the release candidate.

## Continuous integration

`.github/workflows/ci.yml` runs on every pull request, on pushes to `feat/foundation`
and `main`, and on demand:

| Job | Steps |
|---|---|
| Backend | `uv sync --frozen`, Ruff lint, Ruff format check, strict mypy, pytest with coverage against a PostgreSQL 17 service |
| Web | `npm ci`, brand tokens, ESLint, TypeScript, unit tests (including the catalogue contract), production build |
| Docker | Builds the API and web images (not pushed) |

`.github/workflows/e2e.yml` (`End-to-end`) runs the Playwright journeys on demand only,
because they call the model. It needs `OPENROUTER_API_KEY` as a repository secret.
Dependabot opens weekly grouped updates for Python and npm, and monthly updates for
Actions and Docker base images. The groups carry minor and patch releases only, and the
images stay on Python 3.12 and Node 22, so major upgrades are done by hand
(see [`.github/dependabot.yml`](../.github/dependabot.yml)).
