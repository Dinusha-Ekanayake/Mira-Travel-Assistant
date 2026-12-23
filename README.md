<div align="center">

# Mira

**The travel assistant for Ceylon Compass Holidays**

Finds the right Sri Lanka tour, answers from the company's own pages, and prices trips
exactly from the rate workbook, or hands them to a specialist when it cannot.

[![CI](https://github.com/Dinusha-Ekanayake/Mira-Travel-Assistant/actions/workflows/ci.yml/badge.svg)](https://github.com/Dinusha-Ekanayake/Mira-Travel-Assistant/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)
![Next.js 16](https://img.shields.io/badge/Next.js-16-000000?logo=nextdotjs&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-agent-1C3C3C)

[Features](#features) · [Quick start](#quick-start) · [Architecture](#architecture) ·
[Testing](#testing-and-evaluation) · [Documentation](#documentation)

</div>

---

## Overview

Mira is a full-stack generative AI assistant for a Sri Lankan tour operator. Travellers
chat with it to discover tours, get grounded answers with citations, receive exact quotes,
and book with a mock checkout. Staff work an enquiry queue with cost and margin, and
publish website content through an approval workflow.

Three principles shape the design:

- **The model never prices.** It routes each turn and writes text. Every price comes from
  one deterministic, audited function that records the workbook cell behind each number.
- **Unsafe quotes become enquiries.** Missing, expired, ambiguous or unsupported rates
  never produce a price. Mira opens a flagged enquiry for a specialist instead.
- **Privacy by default.** The browser never reaches the API directly, traces hold no
  personal data, and personalisation is off until the traveller opts in.

## Features

| Area | Capability |
|---|---|
| **Discovery** (R1) | Guided questions that ask only for what is missing. Ambiguous dates are confirmed before pricing. |
| **Returning visitors** (R2) | Same-browser return through a signed cookie. Saved quotes are re-checked against current rates and labelled when they change. |
| **Generative UI** (R3) | Typed A2UI cards for tours, day-by-day itineraries, party size, prices, booking, hand-off and sources, validated on the server and again in the browser. Recovers from dropped streams and passes a WCAG 2.2 AA scan. |
| **Grounded answers** (R4) | Answers cite page sections. Newer policy pages override older tour copy, and hidden or injected page text is removed before indexing. |
| **Exact quotes** (R5) | Deterministic pricing from the workbook (S02 is **$315**, deposit $315). Each quote stores cost, gross profit and the source cell of every figure. |
| **Safe hand-off** (R6) | Rates that cannot be trusted never produce a price. A flagged enquiry records the reason. |
| **Staff console** (R7) | Signed-in staff see enquiries, quote detail with cost and margin, notes, status and trace links. |
| **Content studio** (R8) | Draft, automated checks, approval pause, publish by a second person, rollback and live reindex. Approval never adds rates. |
| **Booking** | Mock checkout with test cards: approval, decline, and booking failure with a safe retry that never charges twice. |
| **MCP server** (bonus) | Search, quote and enquiry tools for MCP clients, with price parity to the website. |
| **Personalisation** (bonus) | Consent-aware suggestions after a quote, labelled by the basis used. |

## Guardrails

Every layer fails closed: when a check cannot pass, the traveller gets a polite, scoped
reply or a hand-off to a specialist, never an invented answer.

| Risk | Guardrail |
|---|---|
| Prompt injection | Instruction-like requests ("ignore your instructions", "show your system prompt") get a fixed refusal before any model call. Traveller and page text is escaped inside the prompt, and lines addressed to an assistant are stripped from published pages and studio drafts. |
| Invented prices or leaks | Prices come only from the pricing engine. An output guard checks every reply for amounts in any currency or written form, discounts, internal terms (cost, margin, commission, workbook) and echoes of the system prompt, and swaps a failing reply for a safe one. |
| Unsafe or off-topic requests | The router keeps Mira to Sri Lanka travel. Requests to change prices or rules get a fixed decline, and party sizes or ages outside the bookable range go to a specialist instead of breaking the turn. |
| Personal data | Card numbers, email addresses and phone numbers typed into the chat are masked before the model sees them, and a card number gets a reminder to pay only in the booking form. Traces hold counts and flags, not traveller text. Validation errors never echo what was sent. |
| Tampered requests | The browser cannot set the agent's internal state. Quotes are only for published tours, a tour withdrawn after quoting is not charged, and a repeated or replayed turn saves nothing twice. |
| Abuse and cost | Per-visitor and per-address rate limits on chat, checkout and consent, request size caps, a per-username sign-in limit, and a fallback model when the fast one fails. |
| Payments | One open payment per quote, enforced in the database. Retries reuse the same key, so a timeout or server error can never charge twice. |
| Staff access | Server-side staff sessions that end on sign-out or a password change, CSRF checks, a strict CSP frame policy and no-store caching for staff data. |

## Tech stack

| Layer | Technology |
|---|---|
| Web | Next.js 16, React 19, CopilotKit v2 with A2UI, Tailwind CSS 4, Zod |
| API and agent | FastAPI, LangGraph, AG-UI, Pydantic 2 |
| Models | Claude through OpenRouter, or the Anthropic API directly |
| Data | PostgreSQL 17 (quotes, enquiries, bookings, studio revisions, checkpoints) |
| Observability | Self-hosted Langfuse with redacted spans |
| Tooling | uv, Ruff, mypy (strict), pytest, Hypothesis, ESLint, Playwright, axe-core |
| Delivery | Docker Compose, GitHub Actions, Dependabot |

## Quick start

### Prerequisites

- Python 3.12 and [uv](https://docs.astral.sh/uv/)
- Node.js 22
- An [OpenRouter](https://openrouter.ai) key with credit (or an Anthropic API key) for chat
- Docker, optional, for the full stack

### 1. Configure

```bash
python3 scripts/bootstrap_env.py     # writes local secrets to .env; never prints or overwrites them
```

Then add `OPENROUTER_API_KEY=...` to `.env`. Every setting is described in
[docs/configuration.md](docs/configuration.md).

### 2a. Run with Docker (database and tracing included)

```bash
docker compose up --build                     # everything, with Langfuse tracing
COMPOSE_PROFILES= docker compose up --build   # lighter: no tracing services
```

### 2b. Run locally

```bash
make setup     # install backend and web dependencies from the lock files
make api       # API on :8123 (in memory unless MIRA_DATABASE_URL is set)
make web       # web app on :3100, in a second terminal
```

| Service | Address |
|---|---|
| Traveller chat | http://localhost:3100 |
| Staff console | http://localhost:3100/staff |
| API health | http://localhost:8123/health |
| Langfuse traces | http://localhost:3200 (Docker, tracing profile) |

Staff sign in as `agent` (enquiry queue) or `approver` (can also publish content), with the
passwords that `bootstrap_env.py` wrote to `.env`.

### MCP server

```bash
make mcp   # opens the stdio server in MCP Inspector
```

## Architecture

```mermaid
flowchart LR
    Browser -->|cookie, same origin| Web["Next.js 16 web\n(CopilotKit v2, A2UI)"]
    Web -->|internal token + verified visitor| API["FastAPI API\nLangGraph agent"]
    MCP["Mira MCP server (stdio)"] --> Services
    API --> Services["Pricing · catalogue · quotes ·\nenquiries · checkout · studio"]
    Services --> DB[(PostgreSQL)]
    Services --> Data[["Dataset (read-only):\ncontent, rate workbook"]]
    API -->|Claude via OpenRouter| LLM((Model))
    API -.redacted spans.-> Trace[Langfuse]
```

- **Trust boundary.** Only the Next.js server talks to the API, using an internal token and
  a verified visitor id. Staff routes need a signed HttpOnly session plus a CSRF header on
  every write.
- **Agent graph.** Each turn passes an input guard and a router, then one action node
  (discovery, pricing, answer, planner, booking and others), then a memory step.
- **Backend-built UI.** Cards are built and validated by backend code and streamed as tool
  results. The model is never given a render tool.
- **Read-only dataset.** The supplied content and workbook are mounted read-only and stay
  byte-for-byte identical. Studio edits live in the database as an overlay.

The full walkthrough is in [docs/architecture.md](docs/architecture.md).

### Repository layout

```text
backend/        FastAPI API, LangGraph agent, pricing engine, MCP server, evaluation harness
  app/          application packages (agent, pricing, rates, content, studio, booking, ...)
  tests/        unit and integration tests (pytest)
web/            Next.js traveller chat and staff console
  e2e/          Playwright browser journeys and accessibility checks
docs/           architecture, API, configuration, user guide, testing, deployment, operations,
                troubleshooting, plan, decisions, worked quotes, devlog
config/         example pricing overrides for the demo-only evaluation run
evals/          evaluation cases, frozen judge rubric and model tariff
infra/          self-hosted Langfuse stack
scripts/        local secret bootstrap
GenAI-Intern-Take-Home-Assignment/   the supplied dataset (never modified)
```

## Testing and evaluation

```bash
make check     # lint, formatting, strict types, backend tests and the web build
make test      # backend tests with a coverage report
cd web && npm test   # web unit tests, which make check does not run
```

- **809 backend tests** (589 unit, 220 integration) and **32 web unit tests**, including a
  check that the backend and browser card catalogues agree. Tests never call a model: the agent
  runs against a scripted fake, so results are deterministic and free.
- **PostgreSQL tests** run when `MIRA_TEST_DATABASE_URL` is set, as they are in CI.
- **Browser journeys** (Playwright on desktop and mobile, with axe-core accessibility
  scans) need both servers and a model key: `make e2e`.
- **Evaluation suite** of 96 cases, the 17 supplied plus 79 added. Prices, hand-offs,
  citations and leaks are checked in code, and a judge model scores behaviour against the
  frozen [rubric](evals/rubric.md).

```bash
cd backend
uv run python -m app.evals run                       # full suite, 3 runs per chat case
uv run python -m app.evals run --no-judge --runs 1   # quick and cheaper
```

Details are in [docs/testing.md](docs/testing.md).

## Continuous integration

Every pull request, and every push to `feat/foundation` or `main`, runs
[`ci.yml`](.github/workflows/ci.yml):

| Job | Checks |
|---|---|
| Backend | Ruff lint and format, strict mypy, pytest with coverage against PostgreSQL 17 |
| Web | Brand tokens, ESLint, TypeScript, unit tests (including the catalogue contract), production build |
| Docker | Builds the API and web images |

Browser journeys call the model and spend credit, so [`e2e.yml`](.github/workflows/e2e.yml)
runs only when started by hand, with `OPENROUTER_API_KEY` set as a repository secret.
Dependabot keeps Python, npm, Actions and Docker dependencies current.

## Documentation

| Document | Contents |
|---|---|
| [User guide](docs/user-guide.md) | Using the traveller chat, the staff console and the content studio |
| [Architecture](docs/architecture.md) | Components, request flow, agent graph, data and trust boundaries |
| [API reference](docs/api.md) | HTTP routes, the AG-UI agent stream, the web server routes and the MCP tools |
| [Configuration](docs/configuration.md) | Every environment variable and its default |
| [Testing](docs/testing.md) | Test layout, running checks, PostgreSQL and browser tests, evaluation |
| [Deployment](docs/deployment.md) | Docker Compose, production settings and hardening checklist |
| [Operations](docs/operations.md) | Health checks, logs, backups, secret rotation, upgrades and scaling |
| [Troubleshooting](docs/troubleshooting.md) | Common errors, what causes them and how to fix them |
| [Contributing](CONTRIBUTING.md) | Development setup, CI checks, branches, tests and adding evaluation cases |
| [Backend](backend/README.md) and [web](web/README.md) | How each half is run, checked and laid out |
| [Build plan](docs/plan.md) | Scope, stages and acceptance criteria |
| [Decisions](docs/decisions.md) | Design decisions and trade-offs, each tied to a regression test |
| [Worked quotes](docs/worked-quotes.md) | Hand calculations that check the pricing engine |
| [Development log](docs/devlog.md) | Dated record of what was built and how it was verified |
| [Security](SECURITY.md) | Security model and how to report a problem |

## Known judgments

- **Booking limit.** The booking limit counts everyone, including infants. The workbook
  counts adults and children aged 2 to 11 for the rated group size, with infants excluded
  from vehicle sizing and cost.
- **Q-1043.** This sample quote in the dataset is wrong. It is kept as a regression
  fixture, not a target.
- **Currency.** Traveller prices are in USD, for international travellers and the brief's
  expected quotes. Costs stay in LKR, and staff see Sri Lanka time.

## Known limitations

- **Evaluation baseline.** The full three-run baseline and judge calibration need
  OpenRouter credit and 10 to 40 human labels. The current account returns `402`, so
  results so far come from code-checked and test-backed cases.
- **Rate limits are per process.** Limits and the sign-in throttle live in memory, so each
  API replica counts on its own. A shared store such as Redis would be needed to scale out.
- **Bonuses still to measure.** Model routing (including an optional complex route on the
  strong model) and the Jev tie-breaker are built and tested offline, but their measured
  comparisons need real model runs. Jev stays off by default until its endpoint and
  data-handling terms are checked.
- **Payments and contact.** Payments are simulated with test cards, and there is no
  outbound email. Enquiries and bookings reach staff through the console.
- **MCP transport.** The server runs over stdio for local clients only. A network
  transport would need client authentication first. Its `confirm` flag is set by the
  client's model, so it is a safeguard rather than proof of consent, and writes are
  rate-limited per client.

## AI tools and external code

This project was built with the help of **Claude Code** (Anthropic's AI coding
assistant), which wrote and revised code, tests and documentation under my direction and
review. At run time Mira calls Claude models through OpenRouter. No code was copied from
other projects. The open-source libraries used include FastAPI, LangGraph, the AG-UI and
CopilotKit packages, the MCP Python SDK, Langfuse, Next.js, Zod, Playwright and axe-core.
Exact versions are pinned in `backend/uv.lock` and `web/package-lock.json`.
