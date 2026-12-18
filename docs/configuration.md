# Configuration

All settings come from environment variables. The API reads them with
`pydantic-settings` (`backend/app/config.py`), and also reads the repository-root `.env`
when it exists. The web server reads `process.env`; `npm run dev` and the Playwright
config load the repository-root `.env` for it (`web/scripts/dev.mjs`,
`web/playwright.config.ts`). Docker Compose passes values from `.env` into each container
(`compose.yaml`).

`python3 scripts/bootstrap_env.py` (or `make env`) creates `.env` with every generated
secret. It never overwrites a value you have set, creates the file with owner-only
permissions, and never prints a secret apart from the local Langfuse admin login.
`.env` is gitignored. `.env.example` lists the variables you are expected to edit.

On this page:

- [Model access](#model-access)
- [Jev (optional, off by default)](#jev-optional-off-by-default)
- [Application](#application)
- [Security](#security)
- [Limits](#limits)
- [Tracing](#tracing)
- [Web server](#web-server)
- [Docker Compose and the local Langfuse stack](#docker-compose-and-the-local-langfuse-stack)
- [Evaluation and tests](#evaluation-and-tests)
- [Production rules](#production-rules)

Unless a table says otherwise, a variable is read by the API (and by the MCP server and
the evaluation runner, which share the same `Settings`).

## Model access

| Variable | Default | Purpose |
|---|---|---|
| `OPENROUTER_API_KEY` | none | Key for Claude through OpenRouter. Needed for chat and the evaluation suite. `MIRA_OPENROUTER_API_KEY` is accepted too. |
| `ANTHROPIC_API_KEY` | none | Key for the Anthropic API, used only when `OPENROUTER_API_KEY` is not set. `MIRA_ANTHROPIC_API_KEY` is accepted too. |
| `MIRA_LLM_BASE_URL` | `https://openrouter.ai/api` | Anthropic-compatible endpoint used with `OPENROUTER_API_KEY`. With `ANTHROPIC_API_KEY` alone, the Anthropic SDK's own default endpoint is used and this value is ignored. |
| `MIRA_MODEL_DEFAULT` | `anthropic/claude-sonnet-5.5` | Main model: grounded answers, and the fallback for the other routes. |
| `MIRA_MODEL_FAST` | `anthropic/claude-haiku-5.5` | The router (intent and trip details). |
| `MIRA_MODEL_STRONG` | `anthropic/claude-opus-5.5` | The evaluation judge, and complex answer turns when `MIRA_MODEL_COMPLEX_ROUTE=strong`. |
| `MIRA_MODEL_COMPLEX_ROUTE` | `default` | Model for complex answer turns (comparisons between tours, long or multi-part questions). `default` uses the default model. `strong` tries the strong model first and falls back to the default model if that call fails (recorded as `fallback_from=strong`). |
| `MIRA_LLM_TIMEOUT_SECONDS` | `60` | Per-call timeout, greater than 0 and at most 600. |
| `MIRA_LLM_MAX_RETRIES` | `2` | SDK retries on transient errors, 0 to 5. |

When neither key is set, the API still starts. Every model call then returns a
"not configured" failure, and the traveller gets a scripted "Sorry, I didn't catch that"
reply instead of an answer.

A failed call on the fast model (the router) is retried once on the default model,
recorded as `fallback_from=fast`. A call that asks for the strong model by name (the
judge) is not retried on another model. The planner makes no model call: custom trips
are ranked by code and handed to a specialist.

Model ids use OpenRouter naming. For the Anthropic API, use names such as
`claude-sonnet-5-5`.

## Jev (optional, off by default)

Jev is a bounded judgment model reached over MCP. When it is enabled, Mira asks it to
break a tie only when the normal matcher finds two or more eligible published tours and
no clear winner. The request holds sanitized preferences (known destination ids, length,
trip and traveller type, party counts) and public tour summaries, never names, contact
details, dates or the traveller's own words. The answer must be one of the candidate
tour ids or `abstain`. A timeout, an error, an abstention or any other answer leaves the
normal matcher's choices in place. Jev never sets a price or publishes anything. Startup
does not need any of these settings. Check the endpoint's handshake and data-handling
terms before enabling it.

| Variable | Default | Purpose |
|---|---|---|
| `MIRA_JEV_ENABLED` | `false` | Turn the Jev tie-breaker on. Without `MIRA_JEV_URL` it stays off. |
| `MIRA_JEV_URL` | none | Streamable HTTP address of the Jev MCP server. An empty value means unset. |
| `MIRA_JEV_TOOL` | `decide` | Name of the MCP tool to call (1 to 64 characters). |
| `MIRA_JEV_TIMEOUT_SECONDS` | `3` | Whole-call timeout, connection included (greater than 0, at most 30). |

## Application

| Variable | Default | Purpose |
|---|---|---|
| `MIRA_ENV` | `dev` | `dev`, `test`, `demo` or `prod`. `prod` refuses to start with unsafe settings (see [Production rules](#production-rules)). `demo` is the only value that accepts `MIRA_PRICING_OVERRIDES`. The value is also recorded as a tag on traces. |
| `MIRA_TODAY` | today in Sri Lanka | Fixed booking date (`YYYY-MM-DD`) for reproducible quotes. The brief's expected results use `2026-11-19`. An empty value means the real date. Refused in `prod`. |
| `MIRA_DATASET_ROOT` | the bundled dataset | Folder with `content/`, `rates/rate_sheet_2026-27.xlsx` and `brand/`. The API image sets `/data/dataset`. The web build reads `brand/brand_pack.json` from the same folder (`npm run tokens`). |
| `MIRA_PRICING_OVERRIDES` | none | Path to a YAML overlay of the workbook's Settings tab, for live demos. Refused unless `MIRA_ENV=demo`. See [`config/pricing_overrides.example.yaml`](../config/pricing_overrides.example.yaml). |
| `MIRA_DATABASE_URL` | none | PostgreSQL connection string. Without it, quotes, enquiries, checkouts, visitors, studio revisions, staff sessions and conversation checkpoints are kept in process memory and lost on restart. An empty value means unset. Required in `prod`. |

## Security

| Variable | Read by | Default | Purpose |
|---|---|---|---|
| `MIRA_INTERNAL_TOKEN` | API, web | none | Shared secret that proves a call came from the web server. When it is set, the API refuses every route except `/health` and `/ready` without it (`403`), and trusts the `X-Mira-Visitor` and `X-Mira-Client-Ip` headers only on calls that carry it. Without it (tests, local runs without the web tier), no visitor header is trusted. |
| `MIRA_SESSION_SECRET` | API, web | API: a development value | The API derives the staff session signing key and the password fingerprint key from it. The web server derives the visitor cookie key from it and refuses values shorter than 16 characters. |
| `MIRA_AGENT_PASSWORD` | API | none | Password for the `agent` staff login. Without it the `agent` account does not exist. |
| `MIRA_APPROVER_PASSWORD` | API | none | Password for the `approver` staff login. With neither staff password set, nobody can sign in to the staff page. |
| `MIRA_COOKIE_SECURE` | API, web | API `false`; web `true` when `NODE_ENV=production` | Mark cookies `Secure`. On the web server, `true` or `false` overrides the default. Required in `prod`, which must be served over HTTPS. Set `false` to test a production build over plain HTTP. |
| `MIRA_TRUST_PROXY` | web | `false` | Set `true` only when a reverse proxy in front of the web server appends to `X-Forwarded-For`. The right-most address is then passed to the API for rate limiting. Otherwise a browser-supplied value is never forwarded. |
| `MIRA_LOGIN_FAILURE_DELAY_SECONDS` | API | `0.25` | Pause after a failed staff sign-in (0 to 5), on top of the per-username and per-address limits. |

Staff sign-in is also limited in code (`LoginRateLimiter` in `app/security/staff.py`):
5 failed attempts per username per 5 minutes and 10 per client address per minute.
These limits are not configurable.

## Limits

Chat, checkout and consent limits apply per visitor. The same limits times
`MIRA_RATE_LIMIT_IP_MULTIPLIER` apply per client address when the address is known.
Callers that give neither share one address-sized allowance. Over a limit the API
answers `429` with `Retry-After`. An oversized request gets `413`. Counters live in
memory, per API process. The full behaviour is described in
[api.md](api.md#rate-limits-and-size-caps).

| Variable | Default | Purpose |
|---|---|---|
| `MIRA_AGENT_TURNS_PER_5MIN` | `20` | Chat turns (`POST /agent`) per visitor in five minutes. |
| `MIRA_AGENT_TURNS_PER_DAY` | `200` | Chat turns per visitor per day. |
| `MIRA_CHECKOUT_ATTEMPTS_PER_10MIN` | `10` | `POST /checkout` requests per visitor in ten minutes. |
| `MIRA_CONSENT_CHANGES_PER_10MIN` | `20` | `POST /visitor/consent` requests per visitor in ten minutes. |
| `MIRA_RATE_LIMIT_IP_MULTIPLIER` | `3` | Allowance per client address, as a multiple of the visitor limit. |
| `MIRA_MAX_BODY_BYTES_AGENT` | `262144` | Largest `/agent` request (the whole conversation is sent each turn). |
| `MIRA_MAX_BODY_BYTES_STUDIO` | `524288` | Largest `/staff/studio/...` request. |
| `MIRA_MAX_BODY_BYTES` | `16384` | Largest request on any other route. |
| `MIRA_AGENT_MAX_MESSAGES` | `200` | Most messages accepted in one chat request (`413` above it). |
| `MIRA_AGENT_MAX_THREAD_ID_CHARS` | `128` | Longest accepted conversation id (`422` above it). |

Each size cap must be at least 1024 bytes, each rate and message count at least 1, and
the thread id length at least 8.

The web server has its own fixed cap of 64 KB on the bodies it forwards for checkout,
consent and staff routes (`web/src/server/api.ts`). Chat requests go through the
CopilotKit runtime and are capped only by the API.

## Tracing

| Variable | Default | Purpose |
|---|---|---|
| `MIRA_TRACING` | `true` | Turn Langfuse tracing on or off. Tracing is a no-op without both project keys. `make api` sets it to `false`. |
| `LANGFUSE_BASE_URL` | `http://localhost:3200` | Langfuse API address the API sends spans to. `LANGFUSE_HOST` also works. Compose sets `http://langfuse-web:3000`. |
| `LANGFUSE_UI_URL` | `http://localhost:3200` | Browsable Langfuse address used to build trace links for staff and reports. |
| `MIRA_LANGFUSE_PROJECT_ID` | `mira` | Langfuse project id used in trace links. The bundled stack creates a project with this id. |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` | none | Project keys. `bootstrap_env.py` generates them, and the bundled stack creates its project with them. |

## Web server

These are read by the Next.js server (`web/src/server/`, `web/next.config.ts`,
`web/scripts/`).

| Variable | Default | Purpose |
|---|---|---|
| `MIRA_API_URL` | `http://127.0.0.1:8123` | Where the Next.js server reaches the API. Compose sets `http://api:8123`. |
| `MIRA_API_TIMEOUT_MS` | `15000` | How long the web server waits for the API on checkout, consent and staff calls before answering `504`. Must be a positive whole number; any other value means the default. The chat stream is not subject to it. |
| `MIRA_INTERNAL_TOKEN`, `MIRA_SESSION_SECRET`, `MIRA_COOKIE_SECURE`, `MIRA_TRUST_PROXY` | | See [Security](#security). |
| `MIRA_DATASET_ROOT` | the bundled dataset | Where `npm run tokens` finds `brand/brand_pack.json`. |
| `NODE_ENV` | set by Next.js | `production` makes cookies `Secure` unless `MIRA_COOKIE_SECURE=false`. |
| `COPILOTKIT_TELEMETRY_DISABLED` | `true` | Keeps CopilotKit usage telemetry off. `next.config.ts` forces it to `true`, and the dev launcher sets it when absent. |

## Docker Compose and the local Langfuse stack

`bootstrap_env.py` generates all of these. Compose refuses to start when a required one
is missing, with the message `run scripts/bootstrap_env.py`.

| Variable | Purpose |
|---|---|
| `MIRA_DB_PASSWORD` | Password of the `mira` user in the `app-db` PostgreSQL container. Compose builds `MIRA_DATABASE_URL` from it. |
| `COMPOSE_PROFILES` | `tracing` (written by the bootstrap script) starts the Langfuse services. Set it empty to run without them. |
| `LANGFUSE_DB_PASSWORD`, `LANGFUSE_CLICKHOUSE_PASSWORD`, `LANGFUSE_MINIO_PASSWORD`, `LANGFUSE_REDIS_PASSWORD` | Passwords for the Langfuse stack's own services (`infra/langfuse/compose.yaml`). |
| `LANGFUSE_SALT`, `LANGFUSE_ENCRYPTION_KEY`, `LANGFUSE_NEXTAUTH_SECRET` | Langfuse server secrets. |
| `LANGFUSE_ADMIN_EMAIL`, `LANGFUSE_ADMIN_PASSWORD` | The local Langfuse admin login (`admin@mira.local` by default). |
| `LANGFUSE_IMAGE_TAG` | Langfuse image tag, default `4`. |

## Evaluation and tests

| Variable | Read by | Purpose |
|---|---|---|
| `MIRA_TEST_DATABASE_URL` | pytest | Enables the PostgreSQL integration tests. They are skipped without it. |
| `MIRA_WEB_URL` | Playwright, eval runner | Base address of the web app for browser tests and browser-backed eval cases. Default `http://127.0.0.1:3100`. |
| `MIRA_AGENT_PASSWORD`, `MIRA_APPROVER_PASSWORD` | Playwright | Staff journeys sign in with these and are skipped when they are missing. |
| `MIRA_GIT_COMMIT`, `MIRA_GIT_CLEAN` | eval report | The commit and working-tree state recorded in a report. `make eval` passes them into the container, which has no `.git`. Outside Docker the report reads them from `git`. |
| `MIRA_UID`, `MIRA_GID` | Compose `eval` service | User and group the eval container runs as, so `reports/` stays writable. `make eval` sets them to yours. |
| `EVAL_ARGS` | `make eval` | Options passed to `python -m app.evals run`, for example `EVAL_ARGS="--runs 1 --no-judge"`. |

The test suite is hermetic: `backend/tests/conftest.py` forces `MIRA_TRACING=false` and
removes `MIRA_DATABASE_URL`, whatever `.env` holds.

The evaluation runner keeps your model keys and other settings, but always uses an
in-memory store, a booking date of 19 November 2026, and tracing off unless `--tracing`
is given. The Compose `eval` service also sets `MIRA_ENV=test`.

## Production rules

With `MIRA_ENV=prod`, the API refuses to start, listing every problem, unless all of
these hold (`Settings.assert_production_safe`):

| Rule | Error when broken |
|---|---|
| `MIRA_SESSION_SECRET` is not the development default and has at least 32 characters | `MIRA_SESSION_SECRET is the development default; generate one`, or `... must be at least 32 characters` |
| `MIRA_INTERNAL_TOKEN` is set and has at least 32 characters | `MIRA_INTERNAL_TOKEN must be set`, or `... must be at least 32 characters` |
| The token differs from the session secret | `MIRA_INTERNAL_TOKEN and MIRA_SESSION_SECRET must differ` |
| `MIRA_COOKIE_SECURE=true` | `MIRA_COOKIE_SECURE must be true (serve over HTTPS)` |
| `MIRA_DATABASE_URL` is set | `MIRA_DATABASE_URL must be set (in-memory state is lost on restart)` |
| `MIRA_TODAY` is unset | `MIRA_TODAY must be unset (a fixed date is for tests and demos)` |
| Both staff passwords are set, each with at least 12 characters | `MIRA_AGENT_PASSWORD must be set`, or `... must be at least 12 characters` |

The full message starts with `unsafe production configuration:`. The bootstrap script
generates 43-character secrets and 16-character passwords, which meet these rules. The
rest of the production checklist is in [deployment.md](deployment.md#production-checklist),
and secret rotation is in [operations.md](operations.md#rotating-secrets).
