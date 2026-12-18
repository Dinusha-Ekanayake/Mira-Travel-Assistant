# Configuration

All settings come from environment variables. For local runs they are read from the
repository-root `.env`, which `python3 scripts/bootstrap_env.py` creates. That script
generates every secret, never overwrites a value you have set, and never prints secrets
apart from the local Langfuse admin login. `.env` is gitignored; `.env.example` lists the
variables you are expected to edit.

## Model access

| Variable | Default | Purpose |
|---|---|---|
| `OPENROUTER_API_KEY` | none | Key for Claude through OpenRouter. Needed for chat and evaluation. |
| `ANTHROPIC_API_KEY` | none | Use instead of OpenRouter, together with `MIRA_LLM_BASE_URL=https://api.anthropic.com`. |
| `MIRA_LLM_BASE_URL` | `https://openrouter.ai/api` | Anthropic-compatible endpoint. |
| `MIRA_MODEL_DEFAULT` | `anthropic/claude-sonnet-5.5` | Main model for replies. |
| `MIRA_MODEL_FAST` | `anthropic/claude-haiku-5.5` | Router and other quick calls. |
| `MIRA_MODEL_STRONG` | `anthropic/claude-opus-5.5` | The evaluation judge, and complex answer turns when `MIRA_MODEL_COMPLEX_ROUTE=strong`. |
| `MIRA_MODEL_COMPLEX_ROUTE` | `default` | Model for complex answer turns (comparisons between tours, long or multi-part questions): `default` keeps the default model; `strong` tries the strong model first and falls back to the default model if that call fails (recorded as `fallback_from=strong`). |
| `MIRA_LLM_TIMEOUT_SECONDS` | `60` | Per-call timeout (up to 600). |
| `MIRA_LLM_MAX_RETRIES` | `2` | Retries on transient errors (0 to 5). |

A failed call on the fast model (the router) is retried once on the default model,
recorded as `fallback_from=fast`. The planner itself makes no model call: custom trips are
ranked by code and handed to a specialist.

Model ids use OpenRouter naming. For the Anthropic API, use names such as
`claude-sonnet-5-5`.

## Jev (optional, off by default)

Jev is a bounded judgment model reached over MCP. When it is enabled, Mira asks it to
break a tie only when the normal matcher finds two or more eligible published tours and
no clear winner. The request holds sanitized preferences (known destination ids, length,
trip and traveller type, party counts) and public tour summaries, never names, contact
details, dates or the traveller's own words. The answer must be one of the candidate
tour ids or `abstain`; a timeout, an error, an abstention or any other answer leaves the
normal matcher's choices in place. Jev never sets a price or publishes anything. Startup
does not need any of these settings. Check the endpoint's handshake and data-handling
terms before enabling it.

| Variable | Default | Purpose |
|---|---|---|
| `MIRA_JEV_ENABLED` | `false` | Turn the Jev tie-breaker on. Without `MIRA_JEV_URL` it stays off. |
| `MIRA_JEV_URL` | none | Streamable HTTP address of the Jev MCP server. |
| `MIRA_JEV_TOOL` | `decide` | Name of the MCP tool to call. |
| `MIRA_JEV_TIMEOUT_SECONDS` | `3` | Whole-call timeout, connection included (up to 30). |

## Application

| Variable | Default | Purpose |
|---|---|---|
| `MIRA_ENV` | `dev` | `dev`, `test`, `demo` or `prod`. `prod` refuses to start with unsafe settings. |
| `MIRA_TODAY` | today in Sri Lanka | Fixed booking date for reproducible quotes. The brief's expected results use `2026-11-19`. Left empty, it means the real date. Refused in `prod`. |
| `MIRA_DATASET_ROOT` | the bundled dataset | Location of the content and rate workbook. |
| `MIRA_PRICING_OVERRIDES` | none | Demo-only pricing settings overlay. Refused unless `MIRA_ENV=demo`. |
| `MIRA_DATABASE_URL` | none | PostgreSQL connection string. Without it, state is kept in memory. Required in `prod`. |

## Security

| Variable | Default | Purpose |
|---|---|---|
| `MIRA_INTERNAL_TOKEN` | none | Shared by the web server and the API. The API accepts calls only from the web server when it is set, and trusts the visitor and client-address headers only from such calls. In `prod`: at least 32 characters and different from the session secret. |
| `MIRA_SESSION_SECRET` | development value | Separate keys for the visitor cookie and staff sessions are derived from it. In `prod`: at least 32 characters. |
| `MIRA_AGENT_PASSWORD` | none | Password for the `agent` staff login. Required in `prod`, at least 12 characters. |
| `MIRA_APPROVER_PASSWORD` | none | Password for the `approver` staff login. Required in `prod`, at least 12 characters. |
| `MIRA_COOKIE_SECURE` | API `false`; web `true` when `NODE_ENV=production` | Mark cookies `Secure`. Required in `prod`, which must be served over HTTPS. Set `false` to test a production build over plain HTTP. |
| `MIRA_TRUST_PROXY` | `false` | Web server only. Set `true` when a reverse proxy in front of it sets `X-Forwarded-For`; the right-most address is then passed to the API for rate limiting. Never forward a browser-supplied value. |
| `MIRA_LOGIN_FAILURE_DELAY_SECONDS` | `0.25` | Pause after a failed staff sign-in, on top of the per-username and per-address limits. |

## Limits

Limits apply per visitor; the same limits times `MIRA_RATE_LIMIT_IP_MULTIPLIER` apply per
client address when it is known. Over a limit the API answers `429` with `Retry-After`;
an oversized request gets `413`. Counters are kept in memory, per API process.

| Variable | Default | Purpose |
|---|---|---|
| `MIRA_AGENT_TURNS_PER_5MIN` | `20` | Chat turns per visitor in five minutes. |
| `MIRA_AGENT_TURNS_PER_DAY` | `200` | Chat turns per visitor per day. |
| `MIRA_CHECKOUT_ATTEMPTS_PER_10MIN` | `10` | Checkout requests per visitor in ten minutes. |
| `MIRA_CONSENT_CHANGES_PER_10MIN` | `20` | Consent changes per visitor in ten minutes. |
| `MIRA_RATE_LIMIT_IP_MULTIPLIER` | `3` | Allowance per client address, as a multiple of the visitor limit. |
| `MIRA_MAX_BODY_BYTES_AGENT` | `262144` | Largest chat request (the whole conversation is sent each turn). |
| `MIRA_MAX_BODY_BYTES_STUDIO` | `524288` | Largest content studio request. |
| `MIRA_MAX_BODY_BYTES` | `16384` | Largest request on any other route. |
| `MIRA_AGENT_MAX_MESSAGES` | `200` | Most messages accepted in one chat request. |
| `MIRA_AGENT_MAX_THREAD_ID_CHARS` | `128` | Longest accepted conversation id. |

## Tracing

| Variable | Default | Purpose |
|---|---|---|
| `MIRA_TRACING` | `true` | Turn Langfuse tracing on or off. Tracing is a no-op without keys. |
| `LANGFUSE_BASE_URL` | `http://localhost:3200` | Langfuse API address (`LANGFUSE_HOST` also works). |
| `LANGFUSE_UI_URL` | `http://localhost:3200` | Browsable address used for trace links. |
| `MIRA_LANGFUSE_PROJECT_ID` | `mira` | Langfuse project id used to build links to traces. |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` | none | Project keys, generated for the bundled stack. |
| `COMPOSE_PROFILES` | `tracing` | Set to empty to start Docker Compose without the Langfuse services. |

## Web server

| Variable | Default | Purpose |
|---|---|---|
| `MIRA_API_URL` | `http://127.0.0.1:8123` | Where the Next.js server reaches the API. |
| `MIRA_WEB_URL` | `http://127.0.0.1:3100` | Base address for Playwright tests. |
| `MIRA_API_TIMEOUT_MS` | `15000` | How long the web server waits for the API before answering `504`. Request bodies over 64 KB are refused with `413`. |
| `COPILOTKIT_TELEMETRY_DISABLED` | `true` | Keeps CopilotKit usage telemetry off. |

## Tests

| Variable | Purpose |
|---|---|
| `MIRA_TEST_DATABASE_URL` | Enables the PostgreSQL integration tests. |
