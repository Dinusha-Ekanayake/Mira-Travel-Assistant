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
| `MIRA_MODEL_STRONG` | `anthropic/claude-opus-5.5` | Planner and harder turns. |
| `MIRA_LLM_TIMEOUT_SECONDS` | `60` | Per-call timeout (up to 600). |
| `MIRA_LLM_MAX_RETRIES` | `2` | Retries on transient errors (0 to 5). |

Model ids use OpenRouter naming. For the Anthropic API, use names such as
`claude-sonnet-5-5`.

## Application

| Variable | Default | Purpose |
|---|---|---|
| `MIRA_ENV` | `dev` | `dev`, `test`, `demo` or `prod`. `prod` refuses to start with unsafe settings. |
| `MIRA_TODAY` | today in Sri Lanka | Fixed booking date for reproducible quotes. The brief's expected results use `2026-11-19`. |
| `MIRA_DATASET_ROOT` | the bundled dataset | Location of the content and rate workbook. |
| `MIRA_PRICING_OVERRIDES` | none | Demo-only pricing settings overlay. Refused unless `MIRA_ENV=demo`. |
| `MIRA_DATABASE_URL` | none | PostgreSQL connection string. Without it, state is kept in memory. |

## Security

| Variable | Default | Purpose |
|---|---|---|
| `MIRA_INTERNAL_TOKEN` | none | Shared by the web server and the API. The API accepts calls only from the web server when it is set. Required in `prod`. |
| `MIRA_SESSION_SECRET` | development value | Signs the visitor cookie and staff sessions. Must be replaced in `prod`. |
| `MIRA_AGENT_PASSWORD` | none | Password for the `agent` staff login. |
| `MIRA_APPROVER_PASSWORD` | none | Password for the `approver` staff login. |
| `MIRA_COOKIE_SECURE` | `false` | Mark cookies `Secure`. Required in `prod`, which must be served over HTTPS. |

## Tracing

| Variable | Default | Purpose |
|---|---|---|
| `MIRA_TRACING` | `true` | Turn Langfuse tracing on or off. Tracing is a no-op without keys. |
| `LANGFUSE_BASE_URL` | `http://localhost:3200` | Langfuse API address (`LANGFUSE_HOST` also works). |
| `LANGFUSE_UI_URL` | `http://localhost:3200` | Browsable address used for trace links. |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` | none | Project keys, generated for the bundled stack. |
| `COMPOSE_PROFILES` | `tracing` | Set to empty to start Docker Compose without the Langfuse services. |

## Web server

| Variable | Default | Purpose |
|---|---|---|
| `MIRA_API_URL` | `http://127.0.0.1:8123` | Where the Next.js server reaches the API. |
| `MIRA_WEB_URL` | `http://127.0.0.1:3100` | Base address for Playwright tests. |
| `COPILOTKIT_TELEMETRY_DISABLED` | `true` | Keeps CopilotKit usage telemetry off. |

## Tests

| Variable | Purpose |
|---|---|
| `MIRA_TEST_DATABASE_URL` | Enables the PostgreSQL integration tests. |
