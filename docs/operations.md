# Operations

This page covers running Mira after it is deployed: health checks, logs, backups,
secret rotation, upgrades and what tracing records. How to deploy it in the first place,
and the production checklist, are in [deployment.md](deployment.md). Every setting is in
[configuration.md](configuration.md), and known failure modes are in
[troubleshooting.md](troubleshooting.md).

On this page:

- [What runs](#what-runs)
- [Health checks](#health-checks)
- [Logs](#logs)
- [Backups](#backups)
- [Rotating secrets](#rotating-secrets)
- [Upgrades and schema versions](#upgrades-and-schema-versions)
- [Tracing and redaction](#tracing-and-redaction)
- [Running more than one API process](#running-more-than-one-api-process)

## What runs

| Service | Holds state | Notes |
|---|---|---|
| `web` (Next.js) | No | Signs visitor cookies with `MIRA_SESSION_SECRET` and calls the API with `MIRA_INTERNAL_TOKEN` |
| `api` (FastAPI) | No, apart from in-memory rate-limit counters | Applies the database schema at startup |
| `app-db` (PostgreSQL 17) | Yes: every quote, enquiry, booking, visitor, studio revision, staff session and conversation | Data in the `mira_db_data` volume |
| Langfuse stack (optional) | Yes: traces | Its own PostgreSQL, ClickHouse, MinIO and Redis, all inside Compose |
| Dataset | Read-only | Content pages and the rate workbook, mounted at `/data/dataset` with `:ro` |

The MCP server (`python -m app.mira_mcp`) is not part of the Compose stack. It runs over
stdio on the machine of the person using it, and shares the database when given
`MIRA_DATABASE_URL`.

## Health checks

| Check | Command or endpoint | Healthy answer |
|---|---|---|
| API liveness | `GET http://127.0.0.1:8123/health` | `200 {"status": "ok"}` |
| API readiness | `GET /ready` with `X-Mira-Internal` | `200` with `public_documents`, `durable_state` and `tracing` |
| Web | `GET http://127.0.0.1:3100/` | `200` |
| Database | `pg_isready -U mira -d mira` inside `app-db` | `accepting connections` |

Docker runs these as container health checks:

| Container | Health check | Interval, timeout, start period, retries |
|---|---|---|
| `api` | Python `urllib` request to `http://127.0.0.1:8123/health` | 10 s, 3 s, 20 s, 5 |
| `web` | `wget` of `http://127.0.0.1:3100/` | 10 s, 3 s, 20 s, 5 |
| `app-db` | `pg_isready -U mira -d mira` | 3 s, 3 s, none, 20 |

`/health` answers as soon as the API has finished starting, which includes opening the
database pool and applying the schema. Use `/ready` to confirm the deployment is what you
expect: `durable_state` must be `true` in production, and `public_documents` should
match the number of published pages.

```bash
docker compose ps                                   # health of every service
curl -s http://127.0.0.1:8123/health
set -a; . ./.env; set +a
curl -s -H "X-Mira-Internal: $MIRA_INTERNAL_TOKEN" http://127.0.0.1:8123/ready
```

## Logs

```bash
docker compose logs -f api        # API and agent
docker compose logs -f web        # Next.js server
docker compose logs -f app-db     # PostgreSQL
```

The API logs to stdout in the format `<time> <LEVEL> <logger> <message>` at `INFO`
level. Loggers are named after the area: `mira` (startup), `mira.llm` (model calls),
`mira.agui` (the agent stream), `mira.checkout`, `mira.jev`, `mira.tracing` and the
module names under `app.`.

Contact details, chat text and staff notes are not written to the logs. Model failures
are logged by error type only, and agent errors are logged with their trace id so you can
find the full trace.

Lines worth alerting on:

| Log line | Meaning |
|---|---|
| `agent run failed (trace ...)` | A turn ended with `RUN_ERROR`. The traveller saw a generic error. |
| `model call ... failed: ...` | Provider errors. Many in a row usually mean a key or credit problem. |
| `could not update the enquiry for checkout ...` | A booking succeeded but its enquiry was not updated. Check it by hand. |
| `catalogue refresh failed` | A process could not reload studio publishes. It retries every 30 seconds. |
| `refused run on a thread owned by another visitor` | Someone presented another visitor's conversation id. |

## Backups

All of Mira's own data is in the `mira` database on `app-db`. It includes contact
details from bookings, so store backups as carefully as the database itself.

Back up with `pg_dump` in custom format:

```bash
docker compose exec -T app-db pg_dump -U mira -d mira -Fc > mira-$(date +%F).dump
```

Restore into an empty database, with the API stopped:

```bash
docker compose stop api web
docker compose exec -T app-db dropdb -U mira mira
docker compose exec -T app-db createdb -U mira mira
docker compose exec -T app-db pg_restore -U mira -d mira --no-owner < mira-2026-12-18.dump
docker compose up -d api web
```

The dump includes the LangGraph checkpoint tables (conversations), `schema_migrations`
and `staff_sessions`. Restored staff sessions still end after 8 hours, and at once if the
staff password has changed since the backup.

With a managed PostgreSQL in production, use the provider's automated backups and
point-in-time recovery, and test a restore before you rely on it.

Langfuse keeps its traces in its own services (`langfuse-db`, `clickhouse`, `minio`).
They are not needed to run Mira, and losing them loses only trace history.

## Rotating secrets

`scripts/bootstrap_env.py` never overwrites a value. To rotate a generated secret,
delete its line from `.env` (or your secret store) and run the script again, or set a new
value yourself:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

| Secret | Used by | Effect of a new value | Steps |
|---|---|---|---|
| `MIRA_INTERNAL_TOKEN` | API and web | None for users, once both processes have it. Between the two restarts, calls from the old web server get `403`. | Set the new value for both services, then restart them together: `docker compose up -d api web`. |
| `MIRA_SESSION_SECRET` | API and web | Every visitor cookie becomes invalid, so returning visitors start fresh and lose their saved trip. Every staff session ends. | Set it for both services and restart both. Plan it for a quiet time. |
| `MIRA_AGENT_PASSWORD`, `MIRA_APPROVER_PASSWORD` | API | Every session signed in with the old password ends at the API restart. | Set the new value and restart the API. |
| `MIRA_DB_PASSWORD` | `app-db` and API | PostgreSQL reads it only when the volume is first created. Changing `.env` alone breaks the API's connection. | Change the password in the database first (`ALTER ROLE mira PASSWORD '...'`), then update `.env` and restart the API. |
| Model keys | API | None | Set the new key and restart the API. |

In production keep these values in a secret store rather than a file. `MIRA_ENV=prod`
requires `MIRA_INTERNAL_TOKEN` and `MIRA_SESSION_SECRET` to be at least 32 characters and
different from each other, and staff passwords to be at least 12 characters.

## Upgrades and schema versions

The database schema is applied by the application at startup. There is no separate
migration command.

1. Back up the database (see [Backups](#backups)).
2. Pull the new code and rebuild: `git pull`, then `docker compose up -d --build`.
3. Watch `docker compose logs -f api` until `PostgreSQL checkpointer ready` appears and
   the health check passes.

At startup each API process:

1. Opens the database pool (waiting up to 30 seconds).
2. Takes a PostgreSQL advisory lock, so only one process migrates at a time, and runs the
   LangGraph checkpointer's own setup.
3. Applies `backend/app/db/schema.sql` in one transaction. The file is idempotent
   (`CREATE ... IF NOT EXISTS`, `ADD COLUMN IF NOT EXISTS`), so applying it again changes
   nothing.
4. Records `SCHEMA_VERSION` (currently 3) in `schema_migrations`.

The MCP server applies the same schema when it starts with a database.

A build never downgrades a database. If `schema_migrations` holds a higher version than
the build, startup stops with `SchemaVersionError: database schema is version N, newer
than this build (3); deploy the newer build`. To roll back to an older build after a
schema change, restore the backup taken before the upgrade.

Dataset changes are not upgrades: the supplied dataset is read-only and stays
byte-identical. Content changes go through the [content studio](user-guide.md#content-studio)
and are stored in the database.

## Tracing and redaction

With `MIRA_TRACING=true` and both Langfuse keys set, every traveller turn is one trace
with child spans for each graph node, tool and model call. MCP calls are traced on their
own channel. Each trace is tagged with its channel and `MIRA_ENV`. Staff see a link to
the trace on each enquiry, built from `LANGFUSE_UI_URL` and `MIRA_LANGFUSE_PROJECT_ID`.

Two layers keep personal data out of traces:

1. **Allowlisted inputs.** Callers pass only chosen structured fields into spans: ids,
   counts, flags, rate cells and timing. A traveller's message is recorded only as its
   length and whether it seemed to hold contact details, never its words.
2. **Redaction on every value** (`app/observability/redaction.py`, also installed as
   Langfuse's `mask` hook):

   | Rule | Result |
   |---|---|
   | Email addresses | `[email]` |
   | Card-like numbers (13 to 19 digits, optionally grouped) | `[card]` |
   | Phone-like numbers | `[phone]` |
   | Any field whose name means a name, email, phone, address, card, password, secret, token, cookie, note or contact | `[redacted]` |
   | Strings over 2,000 characters | Cut, with `…[truncated]` |
   | Nesting deeper than 8 levels, lists longer than 200 | Cut |

ISO dates are kept as they are. The tests in `backend/tests/unit/test_tracing_privacy.py`
check these rules.

To turn tracing off, set `MIRA_TRACING=false` (or leave out the keys). The API logs
`tracing disabled ...` and runs normally. The local Langfuse UI is at
`http://localhost:3200`; its admin login is `admin@mira.local` with the password
`bootstrap_env.py` wrote to `.env`.

## Running more than one API process

Several API processes can share one database: startup migrations are serialised by the
advisory lock, and each process polls for studio publishes every 30 seconds. Two limits
remain:

- Rate limits and the staff sign-in throttle are counted in each process's memory, so
  each replica allows the full limit on its own.
- Conversation ownership, quotes, checkouts and staff sessions are in PostgreSQL and are
  shared correctly.

A shared store such as Redis would be needed for exact limits across replicas (see the
README's known limitations).
