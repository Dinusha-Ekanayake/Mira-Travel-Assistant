# Testing

Mira is tested at four levels. The first two run on every push in CI and never call a
model, so they are fast, deterministic and free.

| Level | Tool | What it covers | Model calls |
|---|---|---|---|
| Unit | pytest, Hypothesis | Pricing rules and golden quotes, rate parsing, dates, security, studio checks, UI catalogue, tracing privacy | None |
| Integration | pytest | AG-UI streaming, API security, content catalogue, MCP server, returning visitors, PostgreSQL stores | None (scripted fake) |
| Browser | Playwright, axe-core | Chat, A2UI round trip, booking and staff journeys, consent, studio, resilience, WCAG 2.2 AA | Yes |
| Evaluation | `app.evals` | 88 behavioural cases with code checks and a judge model | Yes |

## Everyday checks

```bash
make check      # everything CI runs
make test       # backend tests with a coverage report
```

Or step by step:

```bash
cd backend
uv run ruff check .            # lint
uv run ruff format --check .   # formatting
uv run mypy app                # strict type checks
uv run pytest -q               # 704 tests

cd ../web
npm run lint
npm run typecheck              # generates Next.js route types, then runs tsc
npm run build
```

## Test layout

```text
backend/tests/
  unit/          510 tests, no I/O beyond the bundled dataset
  integration/   194 tests: API, agent stream, guardrails, MCP, PostgreSQL
  support/       scripted fake model and workbook helpers
  fixtures/      dataset manifest (file hashes) for integrity checks
web/e2e/         Playwright journeys, run on desktop and mobile viewports
```

`tests/conftest.py` makes every run hermetic: tracing is switched off and any
`MIRA_DATABASE_URL` from your `.env` is ignored. The booking date is fixed to
19 November 2026, the date the brief's expected quotes assume.

## PostgreSQL tests

The PostgreSQL integration tests exercise the real database stores: quotes, checkout (including concurrent payments), staff sessions, the content studio and schema upgrades. They use the same pool settings as
the running app and are skipped unless a database is given:

```bash
docker compose up -d app-db
MIRA_TEST_DATABASE_URL=postgresql://mira:<MIRA_DB_PASSWORD>@127.0.0.1:5433/mira uv run pytest -q
```

CI runs them against a PostgreSQL 17 service container.

## Browser tests

The journeys drive the real agent, so both servers and a model key are needed:

```bash
make api        # terminal 1
make web        # terminal 2
cd web && npx playwright install chromium   # once
make e2e
```

Staff journeys sign in with the passwords in `.env`. Failures keep a trace and screenshot in
`web/test-results/`. In GitHub Actions, the `End-to-end` workflow runs them on demand once
`OPENROUTER_API_KEY` is stored as a repository secret.

## Evaluation suite

The suite has 88 cases: the 17 supplied cases, unchanged, plus 71 added. Fifty are
conversations played through the real agent, 33 are backed by pytest tests, 2 by browser
tests, and 3 are planned. Prices, hand-offs, citations and leaks are checked in code. A
judge model scores only behaviour, against the frozen [rubric](../evals/rubric.md).

```bash
cd backend
uv run python -m app.evals run                          # full suite, 3 runs per chat case
uv run python -m app.evals run --no-judge --runs 1      # quick and cheaper
uv run python -m app.evals run --cases S02,S13 --runs 1
uv run python -m app.evals run --requirement R5 --no-judge
uv run python -m app.evals labels reports/eval-*.json   # sheet for human labels
uv run python -m app.evals calibrate evals/labels.jsonl reports/eval-*.json
```

Reports are written to `reports/`, with pass rates per requirement, repeat stability, quote
accuracy, invented-price and hand-off metrics, and spend per route from metered tokens.
Infrastructure errors are counted separately from failures.

## Writing tests

- Never call a real model from pytest. Inject the scripted fake from `tests/support`.
- Never modify the dataset. Read it through the shared fixtures.
- Pair every design decision with a regression test and name it in
  [decisions.md](decisions.md).
