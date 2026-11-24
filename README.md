# Mira: Ceylon Compass Holidays travel assistant

Mira helps travellers find a Sri Lanka tour, answers questions from the company's own
pages, and prices trips exactly from the rate workbook. When a price cannot be given
safely, Mira hands the trip to a specialist with a private, flagged enquiry. Staff work
the enquiry queue, see cost and margin, and publish page changes through an approval
workflow.

Detailed plan: [docs/plan.md](docs/plan.md) · Decisions and trade-offs:
[docs/decisions.md](docs/decisions.md) · Build log: [docs/devlog.md](docs/devlog.md) ·
Worked quotes: [docs/worked-quotes.md](docs/worked-quotes.md)

## What it does

| Area | What you get |
|---|---|
| R1 discovery | Guided questions, at most what is missing; ambiguous dates are confirmed before pricing. |
| R2 returning visitors | Same-browser return via a signed cookie. Saved quotes are re-checked against today's rates and labelled if they changed; passed dates and unconfirmable quotes are handled. |
| R3 UI | Typed A2UI cards (tour, party picker, price, booking form, hand-off, sources), validated on the server and again in the browser. Recovers from dropped streams. WCAG 2.2 AA scan passes. |
| R4 grounded answers | Answers cite page sections; newer policy pages override older tour copy; injected or hidden page text is removed before indexing. |
| R5 quotes | Deterministic pricing from the workbook (S02 = **$315**, deposit $315). Every quote is saved with cost, gross profit and the cell each number came from. |
| R6 missing rates | Missing, expired, ambiguous or unsupported rates never produce a price; a flagged enquiry records the reason. |
| R7 staff | Signed-in staff see enquiries, quote detail with cost and margin, notes, status and trace links. |
| R8 content studio | Draft, automated checks, approval pause, publish by an approver (never their own draft), rollback, and live reindex. Approval never adds rates. |
| Booking | Mock checkout with test cards: approve, decline, booking failure with safe retry (no double charge). |
| Bonus | Mira MCP server (search, quote, enquiry), and consent-aware suggestions. |

## Run it

Prerequisites: Python 3.12 with [uv](https://docs.astral.sh/uv/), Node 22, and an
[OpenRouter](https://openrouter.ai) key with credit. Docker is optional.

```bash
python scripts/bootstrap_env.py        # once: writes local secrets into .env (never prints them)
# then add OPENROUTER_API_KEY=... to .env
```

**Local (no Docker):**

```bash
cd backend && uv sync
MIRA_TRACING=false uv run uvicorn app.api.main:create_app --factory --port 8123

cd web && npm install
npm run dev                            # http://localhost:3100   staff: http://localhost:3100/staff
```

Without `MIRA_DATABASE_URL` everything is kept in memory. Staff sign in as `agent` or
`approver` with the passwords `bootstrap_env.py` wrote to `.env`.

**Docker (database and tracing included):**

```bash
docker compose up --build              # web :3100, API :8123, Langfuse traces :3200
COMPOSE_PROFILES= docker compose up --build   # without tracing
```

**MCP server** (stdio; inspect it with MCP Inspector):

```bash
npx @modelcontextprotocol/inspector uv --directory backend run python -m app.mira_mcp
```

## Checks and evaluation

```bash
cd backend
uv run ruff check . && uv run mypy app && uv run pytest -q     # 348 passed, 2 need a database
uv run python -m app.evals run                                  # the full suite, 3 runs per chat case
uv run python -m app.evals run --no-judge --runs 1              # quick, cheaper
cd ../web && npx tsc --noEmit && npx eslint . && npx playwright test   # needs both servers running
```

The suite has **88 cases**: the 17 supplied, unchanged, plus 71 added. 50 are
conversations played through the real agent. 33 are backed by pytest tests and 2 by
browser tests. 3 are planned. Prices, hand-offs, citations and leaks are checked in
code. A judge model scores only behaviour, against the frozen
[evals/rubric.md](evals/rubric.md). Reports are written to `reports/`. They include
pass rates per requirement, repeat stability, quote accuracy, invented-price and
hand-off metrics, spend per route from metered tokens, and infrastructure errors
counted separately.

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

- **The model never prices.** It routes the turn and writes text. Prices come from one
  deterministic function, and cards are built and validated by backend code.
- **The browser never reaches the API.** The Next server forwards requests with an
  internal token and a verified visitor id.
- **Staff routes need two things.** A signed HttpOnly session, plus a CSRF header on
  every write.
- **Traces hold no personal data.** They record source ids, rate cells and timing, but
  never contact details, raw chats or notes. A test checks this with synthetic data.

## Known judgments

- **Booking limit:** the booking limit counts everyone, including infants. The workbook
  counts adults and children aged 2–11 for the rated group size, with infants excluded
  from vehicle sizing and cost.
- **Q-1043:** this sample quote in the dataset is wrong. It is kept as a regression
  fixture, not a target.
- **Currency:** traveller prices are in USD (international travellers, and the brief's
  expected quotes). Costs stay in LKR, and staff see Sri Lanka time.

## Known limitations

- **Evaluation baseline:** the full three-run baseline and judge calibration need
  OpenRouter credit and 10–40 human labels. The current account returns `402`, so
  results so far come from code-checked and test-backed cases.
- **Planned bonuses:** model-routing comparison (ROUTE-SIMPLE, ROUTE-COMPLEX) and the
  Jev experiment are not run yet. Jev stays off by default.
- **Docker:** there is no `docker compose run eval` service; run the suite with `uv` as
  shown above. The PostgreSQL store tests need `MIRA_TEST_DATABASE_URL`.
- **Payments and contact:** payments are simulated with test cards, and there is no
  outbound email. Enquiries and bookings come back to staff through the console.
- **MCP:** the server runs over stdio for local clients only. A network transport would
  need client authentication first.
  Its `confirm` flag is set by the client's model, so it is a safeguard, not proof of
  consent; writes are rate-limited per client.

## AI tools and external code

This project was built with the help of **Claude Code** (Anthropic's AI coding
assistant), which wrote and revised code, tests and documentation under my direction and
review. At run time Mira calls Claude models through OpenRouter. No code was copied from
other projects. The open-source libraries used include FastAPI, LangGraph, the AG-UI and
CopilotKit packages, the MCP Python SDK, Langfuse, Next.js, Zod, Playwright and axe-core.
Exact versions are pinned in `backend/uv.lock` and `web/package-lock.json`.
