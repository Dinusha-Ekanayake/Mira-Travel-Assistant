# Testing

Mira is tested at four levels. The first two run in CI and never call a model, so they
are fast, deterministic and free. The web app also has 32 unit tests, which run in CI
beside them.

| Level | Tool | What it covers | Model calls |
|---|---|---|---|
| Unit | pytest, Hypothesis | Pricing rules and golden quotes, rate parsing, dates, security, studio checks, UI catalogue, tracing privacy | None |
| Integration | pytest | AG-UI streaming, API security, content catalogue, MCP server, returning visitors, PostgreSQL stores | None (scripted fake) |
| Browser | Playwright, axe-core | Chat, A2UI round trip, booking and staff journeys, consent, studio, resilience, WCAG 2.2 AA | Yes |
| Evaluation | `app.evals` | 96 cases with code checks and a judge model | Yes |

## Everyday checks

```bash
make check      # backend lint, format, types and tests, then web lint, types and build
make test       # backend tests with a coverage report
```

Or step by step:

```bash
cd backend
uv run ruff check .            # lint
uv run ruff format --check .   # formatting
uv run mypy app                # strict type checks
uv run pytest -q               # 817 tests

cd ../web
npm run tokens                 # brand CSS from the dataset's brand pack (dev and build also run it)
npm run lint
npm run typecheck              # generates Next.js route types, then runs tsc
npm test                       # 34 unit tests, including the catalogue contract
npm run build
```

`make check` does not run the web unit tests or build the Docker images, both of which CI
does, so run `npm test` yourself after a web change. The exact CI steps are listed in
[CONTRIBUTING.md](../CONTRIBUTING.md#checks).

## Test layout

```text
backend/tests/
  unit/          595 tests, no I/O beyond the bundled dataset
  integration/   222 tests: API, agent stream, guardrails, MCP, PostgreSQL, eval runner
  support/       scripted fake model, fake Jev, AG-UI chat driver and workbook helpers
  fixtures/      dataset manifest (file hashes), an old schema for upgrade tests and the
                 UI catalogue contract shared with the web tests
web/tests/       32 unit tests (node:test), including the catalogue contract
web/e2e/         Playwright journeys, run on desktop and mobile viewports
```

`tests/conftest.py` makes every run hermetic: tracing is switched off and any
`MIRA_DATABASE_URL` from your `.env` is ignored. The booking date is fixed to
19 November 2026, the date the brief's expected quotes assume.

## PostgreSQL tests

The PostgreSQL integration tests exercise the real database stores: quotes, checkout (including concurrent payments), staff sessions, the content studio and schema upgrades. They use the same pool settings as
the running app and are skipped unless a database is given. They write rows, so use a
separate database rather than the one the app uses:

```bash
docker compose up -d app-db
docker compose exec app-db createdb -U mira mira_test    # once
cd backend
MIRA_TEST_DATABASE_URL=postgresql://mira:<MIRA_DB_PASSWORD>@127.0.0.1:5433/mira_test uv run pytest -q
```

`<MIRA_DB_PASSWORD>` is the value `bootstrap_env.py` wrote to `.env`.

CI runs them against a PostgreSQL 17 service container.

## Browser tests

The journeys drive the real agent, so both servers and a model key are needed:

```bash
make api        # terminal 1
make web        # terminal 2
(cd web && npx playwright install chromium)   # once
make e2e
```

`playwright.config.ts` loads the root `.env`, so the staff journeys sign in with the
generated passwords. They are skipped when `MIRA_AGENT_PASSWORD` is not set. Set
`MIRA_WEB_URL` to test a web app that is not on `http://127.0.0.1:3100`. Failures keep a trace and screenshot in
`web/test-results/`. In GitHub Actions, the `End-to-end` workflow runs them on demand once
`OPENROUTER_API_KEY` is stored as a repository secret.

## Evaluation suite

The suite has 96 cases: the 17 supplied cases, unchanged, plus 79 added. Fifty-one are
conversations played through the real agent (one of them, `DEMO-DAY-MARGIN-25`, runs only
with demo pricing overrides), 41 are backed by pytest tests, 2 by browser tests, and 2 are
planned. Prices, hand-offs, citations and leaks are checked in code. A judge model scores
only behaviour, against the frozen [rubric](../evals/rubric.md).

```bash
cd backend
uv run python -m app.evals run                          # full suite, 3 runs per chat case
uv run python -m app.evals run --no-judge --runs 1      # quick and cheaper
uv run python -m app.evals run --cases S02,S13 --runs 1
uv run python -m app.evals run --case S02 --case S13    # the same, one id per flag
uv run python -m app.evals run --requirement R5 --no-judge
uv run python -m app.evals run --tags pricing --no-judge   # a tag or a category
uv run python -m app.evals labels reports/eval-*.json   # sheet for human labels
uv run python -m app.evals calibrate evals/labels.jsonl reports/eval-*.json
```

`labels` adds the judged runs of every report given to `evals/labels.jsonl`. `calibrate`
counts only label rows taken from the reports given (all rows when none are given).

In Docker, `make eval EVAL_ARGS="--runs 1 --no-judge"` runs the same command and passes the
host's commit and working-tree state into the container (`MIRA_GIT_COMMIT`,
`MIRA_GIT_CLEAN`), since the image has no `.git`.

Reports are written to `reports/`, with pass rates per requirement, repeat stability, quote
accuracy, invented-price and hand-off metrics, spend per route from metered tokens, and
end-to-end latency: p50 and p95 per turn, overall and for the quick-booker cases
(`DISC-QUICK-COMPLETE`, `S02`), with a check that the p95 quick-booker conversation
finishes in under one minute. Infrastructure errors are counted separately from failures.

### Model routing comparison

`--model-default`, `--model-fast` and `--model-strong` replace the model on that route for
one run. The overrides are printed and recorded in the report's metadata, so a candidate
report can be set beside a baseline report:

```bash
uv run python -m app.evals run --tags discovery,pricing --model-fast <candidate model id>
```

`ROUTE-SIMPLE` and `ROUTE-COMPLEX` stay planned until such real runs are made.

### Live pricing-rule demo

`--pricing-overrides <yaml>` runs in the isolated demo environment (`MIRA_ENV=demo`) with a
partial override of the workbook's Settings tab. The file is validated before anything
runs. [`config/pricing_overrides.example.yaml`](../config/pricing_overrides.example.yaml)
sets a 25% day-tour margin, under which S02 costs $295 instead of $315:

```bash
uv run python -m app.evals run --case DEMO-DAY-MARGIN-25 --runs 1 --no-judge \
  --pricing-overrides config/pricing_overrides.example.yaml
docker compose run --rm eval --tags pricing --case DEMO-DAY-MARGIN-25 \
  --pricing-overrides config/pricing_overrides.example.yaml
```

`DEMO-DAY-MARGIN-25` runs only when exactly those overrides are active, so a baseline run
lists it as skipped. Under overrides, conversations that expect a baseline workbook price
(such as S02) are skipped and listed in the report rather than shown as failures. Rerun
the baseline S02 without overrides afterwards. Compose mounts `./config` read-only into the
eval service.

## Writing tests

- Never call a real model from pytest. Inject the scripted fake from `tests/support`.
- Never modify the dataset. Read it through the shared fixtures.
- Pair every design decision with a regression test and name it in
  [decisions.md](decisions.md).

The full conventions, including how to add an evaluation case and which counts to update,
are in [CONTRIBUTING.md](../CONTRIBUTING.md#writing-tests).
