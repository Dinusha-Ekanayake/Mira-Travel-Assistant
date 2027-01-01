# Troubleshooting

Each entry gives the symptom you see, the cause in the code, and the fix. Log lines are
quoted as the API, the web server or Docker Compose print them. The API logs to stdout
at `INFO` level (`docker compose logs api`, or the terminal running `make api`).

On this page:

- [Startup and settings](#startup-and-settings)
- [Database](#database)
- [Model provider](#model-provider)
- [Tracing (Langfuse)](#tracing-langfuse)
- [Jev tie-breaker](#jev-tie-breaker)
- [Web server and API connection](#web-server-and-api-connection)
- [Staff sign-in](#staff-sign-in)
- [Docker Compose](#docker-compose)
- [Tests and browser journeys](#tests-and-browser-journeys)
- [Evaluation CLI](#evaluation-cli)

## Startup and settings

### Compose refuses to start: `run scripts/bootstrap_env.py`

- **Symptom.** `docker compose up` stops with an error such as
  `required variable MIRA_DB_PASSWORD is missing a value: run scripts/bootstrap_env.py`.
- **Cause.** `compose.yaml` marks `MIRA_DB_PASSWORD`, `MIRA_INTERNAL_TOKEN`,
  `MIRA_SESSION_SECRET` and both staff passwords as required (`${VAR:?...}`), and `.env`
  does not have them.
- **Fix.** Run `python3 scripts/bootstrap_env.py` (or `make env`) from the repository
  root. It adds only the missing values and never overwrites existing ones.

### The API exits with `unsafe production configuration:`

- **Symptom.** With `MIRA_ENV=prod`, the API stops at startup with
  `RuntimeError: unsafe production configuration: ...` followed by a list of problems.
- **Cause.** `Settings.assert_production_safe()` refuses development defaults, short
  secrets, a missing database, insecure cookies and a fixed `MIRA_TODAY`.
- **Fix.** Fix every item in the list. Each message names its setting; the full table is
  in [configuration](configuration.md#production-rules).

### The API exits with a settings validation error

- **Symptom.** A Pydantic `ValidationError` for `Settings` at startup, for example
  `Input should be 'dev', 'test', 'demo' or 'prod'` for `env`.
- **Cause.** A `MIRA_` value is outside its allowed range or type (for example
  `MIRA_LLM_TIMEOUT_SECONDS=0`, `MIRA_MAX_BODY_BYTES=100`, `MIRA_ENV=production`).
- **Fix.** Correct the value. Allowed ranges are listed in
  [configuration](configuration.md). An empty `MIRA_TODAY`, `MIRA_DATABASE_URL` or
  `MIRA_JEV_URL` means unset and is not an error.

### Pricing overrides are refused

- **Symptom.** Startup or an eval run fails with
  `pricing overrides are only allowed when MIRA_ENV=demo (got 'dev')`, or another
  `OverridesError` such as an unknown key or a duplicate key.
- **Cause.** `MIRA_PRICING_OVERRIDES` (or `--pricing-overrides`) is accepted only in the
  demo environment, and the file is validated before use.
- **Fix.** Set `MIRA_ENV=demo` for the API, or remove the setting. For the eval CLI the
  flag itself selects the demo environment. Start from
  [`config/pricing_overrides.example.yaml`](../config/pricing_overrides.example.yaml).

### Startup warnings that are expected

These lines are informational and do not stop the API:

| Log line | Meaning |
|---|---|
| `MIRA_DATABASE_URL not set: conversation state is in-process only` | Running in memory. Everything is lost on restart. |
| `MIRA_INTERNAL_TOKEN not set: API answers any local caller ...` | Development without the web tier. Never in production. |
| `no staff passwords configured: the staff page is disabled` | Nobody can sign in to `/staff`. |
| `content/rates conflict: T06 page says ...` | A known difference between a page and the workbook, also shown to staff. |
| `tracing disabled (MIRA_TRACING=false)` | See [Tracing](#tracing-langfuse). |

## Database

### Startup hangs, then fails with `PoolTimeout`

- **Symptom.** With `MIRA_DATABASE_URL` set, the API (or the MCP server) waits about 30
  seconds at startup and then fails with `psycopg_pool.PoolTimeout`. The pool logs
  connection errors before that, such as `connection refused` or
  `password authentication failed for user "mira"`.
- **Cause.** The lifespan opens the pool with `pool.open(wait=True, timeout=30)`, so the
  database must be reachable before the first request is served.
- **Fix.**
  - Check the address. Inside Compose the host is `app-db:5432`. From your machine it is
    `127.0.0.1:5433`, for example
    `MIRA_DATABASE_URL=postgresql://mira:<MIRA_DB_PASSWORD>@127.0.0.1:5433/mira make api`.
  - Check that `app-db` is healthy: `docker compose ps app-db`.
  - A password error after `.env` was recreated means the `mira_db_data` volume was
    initialised with the old `MIRA_DB_PASSWORD`. PostgreSQL reads the password only on
    first start. Put the old password back in `.env`, or, if the data can be thrown
    away, remove the volume with `docker compose down -v` (this deletes every quote,
    enquiry and booking).

### `SchemaVersionError: database schema is version N, newer than this build`

- **Cause.** `apply_schema()` found a higher number in `schema_migrations` than this
  build's `SCHEMA_VERSION` (3). A newer build has already migrated the database.
- **Fix.** Deploy the newer build. Do not delete rows from `schema_migrations`. See
  [operations](operations.md#upgrades-and-schema-versions).

### Startup waits on the schema lock

- **Symptom.** Several API or MCP processes start at once and one of them waits before
  logging `PostgreSQL checkpointer ready`.
- **Cause.** Startup takes a PostgreSQL advisory lock (`SCHEMA_LOCK_ID = 0x4D495241`,
  decimal `1296650817`) around the checkpointer setup and `schema.sql`, so only one
  process migrates at a time. The others wait for it. This is normal and short.
- **Fix.** Only if the wait does not end, find the session holding the lock:

  ```sql
  SELECT l.pid, a.state, a.query_start, a.query
  FROM pg_locks l JOIN pg_stat_activity a USING (pid)
  WHERE l.locktype = 'advisory' AND l.objid = 1296650817;
  ```

  A process that died mid-startup releases its lock when its connection closes. If a
  connection is stuck, end it with `SELECT pg_terminate_backend(<pid>);` and restart the
  waiting process.

### Data disappears after a restart

- **Cause.** `MIRA_DATABASE_URL` is not set, so quotes, enquiries, bookings, visitors,
  studio revisions, staff sessions and conversations are kept in memory. `make api` runs
  this way unless you set the variable.
- **Fix.** Set `MIRA_DATABASE_URL`. Docker Compose sets it for you.

## Model provider

Chat calls the model through an Anthropic-compatible endpoint: OpenRouter by default.
Failed calls never crash a turn. The client turns them into an `LLMFailure` and the node
gives a scripted reply. The API log shows the failure:

```text
WARNING mira.llm model call router failed: AuthenticationError
INFO mira.llm model call router failed on fast: api_error
```

| Symptom in the chat | Log | Cause | Fix |
|---|---|---|---|
| Every typed message gets "Sorry, I didn't catch that." | No `mira.llm` lines at all | No key is set, so every call returns `not_configured` without reaching a provider. | Set `OPENROUTER_API_KEY` (or `ANTHROPIC_API_KEY`) and restart the API. |
| As above | `model call ... failed: AuthenticationError` | `401`: the key is wrong or revoked. | Replace the key. |
| As above | `model call ... failed: APIStatusError` | `402`: the OpenRouter account has no credit. | Add credit, or switch provider. |
| As above, after a long pause | `model call ... failed on fast: timeout` | No answer within `MIRA_LLM_TIMEOUT_SECONDS` (default 60) after `MIRA_LLM_MAX_RETRIES` retries. | Check the provider's status. Lower the timeout if turns hang too long. |
| As above | `model call ... failed: <another error type>` | Any other provider error, for example a model id the endpoint does not know. | Model ids use OpenRouter naming (`anthropic/...`) unless you call the provider directly. Check `MIRA_MODEL_*`. |
| Questions get "Ask our team" instead of an answer, while other turns work | `model call grounded_answer failed ...` | The router works but the default model (or the strong model on the complex route) fails. | As above, for `MIRA_MODEL_DEFAULT` or `MIRA_MODEL_STRONG`. |

What still works without a model: card buttons (choosing a tour, the "Who is
travelling?" card, "Book this trip", "Try again") are mapped by code, and pricing,
checkout, the staff console and the studio make no model calls. A failed router call on
the fast model is retried once on the default model before the scripted reply is used.

## Tracing (Langfuse)

| Symptom | Cause | Fix |
|---|---|---|
| Log: `tracing disabled (MIRA_TRACING=false)` | Tracing is switched off. `make api` and the test suite always switch it off. | Set `MIRA_TRACING=true`. |
| Log: `tracing disabled: Langfuse keys are not configured` | `LANGFUSE_PUBLIC_KEY` or `LANGFUSE_SECRET_KEY` is missing. | Run `scripts/bootstrap_env.py`; it generates both. |
| No "Open the conversation trace" link on enquiries | Tracing is off, so `trace_url` is `null`. | Turn tracing on. Old enquiries keep no link. |
| Trace links open the wrong host | `LANGFUSE_UI_URL` points to an address your browser cannot reach. | Set it to the browsable Langfuse address (`http://localhost:3200` locally). `LANGFUSE_BASE_URL` is the address the API sends to and may differ. |
| Langfuse at `:3200` does not load | The `tracing` profile is not active. | Check `COMPOSE_PROFILES=tracing` in `.env`, or run `docker compose --profile tracing up`. |

Tracing failures never stop the API: without a working Langfuse the app runs and simply
records nothing.

## Jev tie-breaker

| Symptom | Cause | Fix |
|---|---|---|
| Log at startup: `MIRA_JEV_ENABLED is set without MIRA_JEV_URL: Jev stays off` | Enabled without an address | Set `MIRA_JEV_URL`, or set `MIRA_JEV_ENABLED=false`. |
| Log: `Jev timed out; using the normal matcher` | No answer within `MIRA_JEV_TIMEOUT_SECONDS` (default 3, connection included) | Raise the timeout (at most 30), or check the Jev endpoint. |
| Log: `Jev call failed (<ErrorType>); using the normal matcher` | Connection, protocol or tool error | Check the URL and `MIRA_JEV_TOOL` (default `decide`). |

In every case the traveller still gets the normal matcher's tours. Jev is off by
default and nothing else depends on it.

## Web server and API connection

There is no CORS configuration, by design: the browser never calls the API. It calls the
Next.js server, which calls the API with the internal token. If you see CORS errors in
the browser console, something is calling `http://localhost:8123` from a page directly.
Point it at the Next.js routes in [api.md](api.md#web-server-routes) instead.

| Symptom | Cause | Fix |
|---|---|---|
| The chat page fails to load; the web log shows `MIRA_SESSION_SECRET is not configured` | The web server needs `MIRA_SESSION_SECRET` (at least 16 characters) to sign the visitor cookie. | Run `scripts/bootstrap_env.py`. `npm run dev` and `npm run start` load the root `.env`; in a container, pass the variable yourself. |
| Every chat message shows "Mira lost the connection ..."; the staff page shows `forbidden` | `403` from the API: the web server's `MIRA_INTERNAL_TOKEN` differs from the API's, or is missing. | Give both processes the same token, then restart both. |
| Staff page: "The staff service is not reachable right now." or "Something went wrong."; checkout says "We couldn't confirm the result" | The web server cannot reach `MIRA_API_URL` (`503`), or the API took longer than `MIRA_API_TIMEOUT_MS` (`504`). | Start the API. Check `MIRA_API_URL` (`http://127.0.0.1:8123` locally, `http://api:8123` in Compose). |
| Rate limits hit a whole office at once | Without a trusted proxy the web server sends no client address, so limits fall back to per visitor. With `MIRA_TRUST_PROXY=true` and no proxy appending `X-Forwarded-For`, addresses are unreliable. | Set `MIRA_TRUST_PROXY=true` only behind a proxy that appends `X-Forwarded-For`. |
| `curl http://localhost:8123/staff/me` returns `403` | The API requires `X-Mira-Internal` on every route except `/health` and `/ready`. | Call through the web server, or add the header from `.env` when debugging. |
| Opening the dev server by a LAN address or another host name misbehaves | `next.config.ts` allows only `127.0.0.1` as an extra development origin. | Use `http://localhost:3100` or `http://127.0.0.1:3100` in development. |

## Staff sign-in

| Message | Cause | Fix |
|---|---|---|
| "Wrong username or password." | The account does not exist or the password is wrong. An account exists only when its password variable is set. | Use `agent` or `approver` with the password from `.env`. |
| `too many attempts; try again later` (`429`) | 5 failed attempts for that username in 5 minutes, or 10 from one address in a minute | Wait for `Retry-After`. Restarting the API also clears the in-memory counters. |
| `missing CSRF header` (`403`) | A write without `X-Mira-CSRF: 1`. The staff page always sends it, so this means a hand-made request. | Add the header. |
| Signed out after a restart | A changed staff password ends every session made with the old one. In memory mode, every session ends on restart. | Sign in again. |
| Signed in over plain HTTP, but the session never sticks | `MIRA_COOKIE_SECURE=true` (or a production build of the web server, which defaults to secure cookies) and the page is not served over HTTPS | Serve over HTTPS, or set `MIRA_COOKIE_SECURE=false` for a local production build. |

## Docker Compose

### Port already in use

- **Symptom.** `Bind for 127.0.0.1:8123 failed: port is already allocated` (or 3100,
  5433, 3200).
- **Cause.** Compose publishes `app-db` on `5433`, `api` on `8123`, `web` on `3100` and
  the Langfuse UI on `3200`, all on `127.0.0.1`. A `make api` or `make web` from another
  terminal, or another PostgreSQL, already holds the port.
- **Fix.** Stop the other process (`lsof -i :8123` shows it), or change the left-hand
  port in `compose.yaml` for your machine only.

### The web container waits forever

- **Cause.** `web` starts only when the `api` health check passes, and the API waits for
  `app-db`. A failing API (see [Database](#database)) keeps `web` waiting.
- **Fix.** Read `docker compose logs api`.

### Out-of-memory restarts

Each service has a memory limit (`app-db` 384 MB, `api` 768 MB, `web` 512 MB). On a very
small host the Langfuse stack can push the total over the machine's memory. Run without
it: `COMPOSE_PROFILES= docker compose up --build` (or `make up-lite`).

## Tests and browser journeys

| Symptom | Cause | Fix |
|---|---|---|
| PostgreSQL tests are skipped | `MIRA_TEST_DATABASE_URL` is not set. | Set it (see [testing](testing.md#postgresql-tests)). |
| The dataset integrity test fails | A file in `GenAI-Intern-Take-Home-Assignment/` changed, often line endings or an editor reformatting it. | Restore it: `git checkout -- GenAI-Intern-Take-Home-Assignment`. |
| `test_case_file_shape_and_counts` fails | `evals/cases.jsonl` changed without updating the counts. | See [contributing](../CONTRIBUTING.md#adding-evaluation-cases). |
| Playwright: `Executable doesn't exist at ...` | Browsers are not installed. | `cd web && npx playwright install chromium`. |
| Playwright: connection refused at `127.0.0.1:3100` | The servers are not running. | Start `make api` and `make web` first, or set `MIRA_WEB_URL`. |
| Staff journeys are skipped | `MIRA_AGENT_PASSWORD` or `MIRA_APPROVER_PASSWORD` is missing from the root `.env`. | Run `scripts/bootstrap_env.py`. |
| Chat journeys fail with scripted replies | The API has no working model key (see [Model provider](#model-provider)). | Browser journeys call the real model and need credit. |
| `Module not found` for `brand.generated.css` | The brand tokens are generated, not committed, and Next.js was started without `npm run dev` or `npm run build`, which generate them first. | Run `npm run tokens` once. It reads `brand/brand_pack.json` from `MIRA_DATASET_ROOT` (default: the bundled dataset). |

## Evaluation CLI

`uv run python -m app.evals run` exits with `0` when every selected case passed every
run, `1` when any case failed, and `2` for the input errors below.

| Message | Cause | Fix |
|---|---|---|
| `No model credentials: set OPENROUTER_API_KEY in .env` | Chat cases were selected and no key is set. | Set a key, or select only pytest-backed cases with `--case`. |
| `unknown case ids: X` | `--cases` or `--case` named an id that does not exist. | Check the ids in `evals/cases.jsonl` and the seed file. |
| `Pricing overrides refused: ...` | The overrides file is invalid. | Fix the YAML; see the example in `config/`. |
| `skipped S02: ...` lines | Under pricing overrides, cases that expect a baseline price are skipped on purpose. | Rerun them without overrides. |
| Browser cases fail with `run failed: web app not reachable at ...` | Browser-backed cases need the web app running. | Start the API and web, or set `MIRA_WEB_URL`. |
| `run failed: npx not found` | Node.js is not on `PATH`. | Install Node.js 22. |
| Many runs count as "infrastructure errors" in the report | Provider errors (`402`, `401`, timeouts) or judge failures. | Fix the provider, then rerun. These runs are reported apart from behaviour failures. |
| `make eval` cannot write `reports/` | The container runs as `MIRA_UID:MIRA_GID`. | Use `make eval`, which passes your ids, rather than `docker compose run eval` directly. |
