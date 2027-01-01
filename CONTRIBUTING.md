# Contributing

This guide covers setting up a development machine, the checks every change must pass,
how branches and pull requests flow, and the conventions for tests and evaluation cases.
For what each part of the system does, start with [docs/architecture.md](docs/architecture.md).

## Ground rules

- **The dataset is read-only.** Nothing under
  `GenAI-Intern-Take-Home-Assignment/ceylon-compass-dataset/` may change, not even line
  endings or a trailing newline. See [The supplied dataset](#the-supplied-dataset).
- **The model never prices.** Prices come only from the pricing engine in
  `backend/app/pricing/`. A change that lets model text carry a price will be rejected.
- **Tests never call a model.** Unit and integration tests use the scripted fake model, so
  CI is deterministic and free. Only the browser journeys and the evaluation suite make
  real model calls, and neither runs on push.
- **No secrets in the repository.** Local secrets live in `.env`, which is ignored by Git.
  `.env.example` lists every setting with no values filled in.

## Development setup

### Requirements

| Tool | Version | Where it is pinned |
|---|---|---|
| Python | 3.12 (3.13 is not supported) | `requires-python = ">=3.12,<3.13"` in `backend/pyproject.toml` |
| [uv](https://docs.astral.sh/uv/) | any recent release | `backend/uv.lock` holds the exact package versions |
| Node.js | 22 | the CI workflow and `web/Dockerfile` (there is no `.nvmrc` or `engines` field) |
| npm | the one bundled with Node.js 22 | `web/package-lock.json` holds the exact package versions |
| Docker | optional | needed for the local PostgreSQL, the full stack and `make eval` |

### First run

From the repository root:

```bash
make setup
```

This runs three steps, which you can also run on their own:

```bash
python3 scripts/bootstrap_env.py          # writes local secrets to .env; never overwrites a value
cd backend && uv sync --frozen            # Python dependencies, dev tools included
cd web && npm ci --no-audit --no-fund     # Node dependencies
```

Add `OPENROUTER_API_KEY=...` (or `ANTHROPIC_API_KEY=...`) to `.env` if you want to chat
with Mira. The tests do not need a key. Every setting is described in
[docs/configuration.md](docs/configuration.md).

### Running the app

```bash
make api       # API on http://localhost:8123, with reload
make web       # web app on http://localhost:3100, in a second terminal
make mcp       # the MCP server in MCP Inspector
```

`make api` keeps quotes, enquiries and studio revisions in memory unless
`MIRA_DATABASE_URL` is set. `make web` runs `npm run dev`, which loads the root `.env`
and regenerates the brand tokens before starting Next.js.

### Local PostgreSQL

The Compose file has an application database that listens on `127.0.0.1:5433`:

```bash
docker compose up -d app-db
```

To run the API against it, set `MIRA_DATABASE_URL` in `.env`:

```bash
MIRA_DATABASE_URL=postgresql://mira:<MIRA_DB_PASSWORD>@127.0.0.1:5433/mira
```

The API creates and upgrades its own tables on start-up, so there is no migration step.

The PostgreSQL tests write rows, so give them their own database rather than the one the
API uses:

```bash
docker compose exec app-db createdb -U mira mira_test
cd backend
MIRA_TEST_DATABASE_URL=postgresql://mira:<MIRA_DB_PASSWORD>@127.0.0.1:5433/mira_test uv run pytest -q
```

Without `MIRA_TEST_DATABASE_URL`, those tests are skipped and the rest still run.

## Checks

CI ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs three jobs on every push
to `feat/foundation` or `main` and on every pull request. Run the same commands before you
push.

### Backend

From `backend/`:

```bash
uv sync --frozen
uv run ruff check .
uv run ruff format --check .
uv run mypy app
uv run pytest -q --cov --cov-report=term-missing:skip-covered
```

CI sets `MIRA_TRACING=false` and points `MIRA_TEST_DATABASE_URL` at a PostgreSQL 17
service, so the PostgreSQL tests run there. Locally, `tests/conftest.py` switches tracing
off and ignores any `MIRA_DATABASE_URL` from `.env`, so a plain `uv run pytest -q` is
hermetic.

To fix lint and formatting in place:

```bash
uv run ruff check --fix .
uv run ruff format .
```

### Web

From `web/`:

```bash
npm ci --no-audit --no-fund
npm run tokens       # generates src/styles/brand.generated.css from the brand pack
npm run lint
npm run typecheck    # next typegen, then tsc --noEmit
npm test             # node:test unit tests, including the catalogue contract
npm run build
```

### Docker

CI also builds both images without pushing them:

```bash
docker build backend
docker build -f web/Dockerfile .
```

The web image is built from the repository root because it reads the brand pack from the
dataset.

### The make targets

| Target | Runs |
|---|---|
| `make check-backend` | Ruff lint, Ruff format check, mypy and pytest (no coverage report) |
| `make check-web` | ESLint, the type check and the production build |
| `make check` | both of the above |
| `make test` | pytest with the coverage report CI prints |

`make check` does not run the web unit tests or the Docker builds, so run `npm test` in
`web/` as well before you push a web change.

## Branches, commits and pull requests

- `feat/foundation` is the default branch. Branch from it and open the pull request
  against it.
- Name branches by the kind of change: `feat/...`, `fix/...`, `docs/...` or `chore/...`.
- Write commit subjects as short imperative sentences in sentence case, for example
  "Add a user guide for the traveller chat and the staff console". Keep each commit to one
  concern.
- Never force-push a shared branch or rewrite its history.
- A pull request should:
  - pass all three CI jobs;
  - add or update tests for the behaviour it changes;
  - update the documentation it makes stale (the setting tables in
    [docs/configuration.md](docs/configuration.md), the routes in
    [docs/api.md](docs/api.md), and the test and case counts listed under
    [Counts the documentation states](#counts-the-documentation-states));
  - record any design decision in [docs/decisions.md](docs/decisions.md) with the test
    that guards it.
- Dependabot opens pull requests weekly for Python (uv) and npm, and monthly for GitHub
  Actions and Docker. The Python and npm groups carry minor and patch releases only, and
  base images get patch releases only. Major releases, the pinned `@a2ui/web_core` and `@ag-ui/client`, and new
  Python or Node image lines are upgraded by hand, in a pull request that also changes the
  code they need. Merge a Dependabot pull request only when CI is green.

## Writing tests

### Backend

| Place | What goes there |
|---|---|
| `backend/tests/unit/` | Fast tests with no I/O beyond reading the bundled dataset |
| `backend/tests/integration/` | The API, the agent stream, guardrails, the MCP server, the PostgreSQL stores and the eval runner |
| `backend/tests/support/` | Shared helpers: `fake_llm.py` (the scripted `FakeLLM`), `fake_jev.py`, `agent_wire.py` (drives a chat over AG-UI) and `workbook.py` |
| `backend/tests/fixtures/` | The dataset manifest, an old schema for upgrade tests and the UI catalogue contract |

- Never call a real model. Inject `FakeLLM` from `tests/support/fake_llm.py` and script
  the router output and replies the test needs.
- Read the dataset through the shared fixtures in `tests/conftest.py` (`dataset_root`,
  `rate_book`), and mark tests that read it with `@pytest.mark.dataset`. Markers are
  strict, so an unregistered marker fails the run.
- Name tests as sentences that state the behaviour, for example
  `test_dataset_matches_recorded_manifest`.
- Use Hypothesis for rules with a wide input space, as
  `tests/unit/test_pricing_rules.py` does.
- PostgreSQL tests must skip cleanly when `MIRA_TEST_DATABASE_URL` is not set. Copy the
  `pytestmark` pattern from `tests/integration/test_pg_store.py`.
- Prices in assertions come from independent hand calculations. Record new ones in
  [docs/worked-quotes.md](docs/worked-quotes.md).

### Web

- Unit tests live in `web/tests/*.test.ts` and use the built-in `node:test` runner. Run
  them with `npm test`.
- Browser journeys live in `web/e2e/*.spec.ts` and use Playwright with axe-core. They
  drive the real agent, so they need both servers and a model key. Run them with
  `make e2e`, never in the push workflow.

### The UI catalogue contract

The card catalogue is defined twice: in Pydantic (`backend/app/ui/catalog.py`) and in Zod
(`web/src/mira/catalog/definitions.ts`). Both sides are checked against
`backend/tests/fixtures/ui_catalog_contract.json`. After a deliberate change to a card:

1. Update both definitions.
2. Rewrite the fixture from the Zod side: `cd web && npm run contract -- --write`.
3. Confirm the Pydantic side agrees:
   `cd backend && uv run pytest tests/unit/test_catalog_contract.py`.

If only one side changes, one of the two tests fails.

## The supplied dataset

`GenAI-Intern-Take-Home-Assignment/ceylon-compass-dataset/` holds the content pages, the
rate workbook, the brand pack and the 17 seed evaluation cases. It must stay byte-for-byte
identical to the supplied files. Several things enforce this:

| Guard | Effect |
|---|---|
| `.gitattributes` (`GenAI-Intern-Take-Home-Assignment/** -text`) | Git never converts line endings in the dataset |
| `.editorconfig` | Editors leave its charset, line endings and whitespace alone |
| `backend/tests/integration/test_dataset_integrity.py` | Fails if any file differs from the hashes in `backend/tests/fixtures/dataset_manifest.json` |
| `compose.yaml` | Mounts the dataset read-only into the containers |

Do not edit, reformat or regenerate anything in that folder, and do not update the
manifest to make the integrity test pass. Content changes belong in the content studio,
which stores them in the database as an overlay. Fixes to the rate data belong in the
import code, which normalises the workbook without changing it.

## Adding evaluation cases

The suite combines two files:

- `GenAI-Intern-Take-Home-Assignment/ceylon-compass-dataset/evals/eval_seed.jsonl`: the
  17 supplied seed cases. Never change it.
- `evals/cases.jsonl`: the added cases, one JSON object per line. Lines that start with
  `//` are comments and are skipped by the loader.

### Case fields

| Field | Required | Meaning |
|---|---|---|
| `id` | yes | Unique id matching `^[A-Z0-9][A-Z0-9-]{1,40}$`, for example `DISC-QUICK-COMPLETE` |
| `category` | yes | Free-text group such as `discovery` or `pricing`; it also counts as a tag |
| `requirement` | yes | One of `R1` to `R8`, `CHECKOUT`, `GUARD` or `BONUS` |
| `bucket` | yes | `core`, `extended`, `checkout` or `bonus` (`seed` is for the supplied cases) |
| `mode` | no | `chat` (default), `pytest` or `playwright` |
| `turns` | chat | A list of turns, each with either `text` or an `action` (`name` and `context`), plus optional `new_session` or `new_visitor` flags |
| `expected` | chat | `type` is `quote`, `quote_sequence`, `flag_no_price`, `behaviour` or `checks`, with `tour`, `price_usd`, `deposit_usd`, `quotes` or a `behaviour` sentence as the type needs |
| `checks` | no | Code checks over the conversation, such as `max_questions`, `components_include`, `text_includes_any`, `enquiry_kind` or `cites_any` |
| `pytest` | active pytest cases | Test node ids relative to `backend/`, such as `tests/integration/test_eval_backing.py::test_name` |
| `playwright` | active playwright cases | Test titles as `e2e/<file>.spec.ts::<title>` |
| `status` | no | `active` (default) or `planned` |
| `note` | no | Why a case is planned or how to read it |
| `tags` | no | Extra labels for `--tags` |
| `pricing_overrides` | no | Demo cases only: the run is skipped unless exactly these overrides are active |

Unknown fields are rejected. A chat case needs `turns` and `expected`. An `expected` with a
`behaviour` sentence is scored by the judge model against
[evals/rubric.md](evals/rubric.md). Prices, hand-offs, citations and leaks are always
checked in code.

### Steps

1. Add the line to `evals/cases.jsonl`. Take any expected price from an independent hand
   calculation, not from the engine's output.
2. For a `pytest` case, write the named test first. A unit test,
   `test_every_pytest_node_named_by_a_case_exists`, fails if a named node does not exist.
3. Update the counts (see below).
4. Run the case file test:

   ```bash
   cd backend
   uv run pytest tests/unit/test_eval_cases_file.py -q
   ```

5. Optionally run the new chat case for real. This calls the model and spends credit:

   ```bash
   uv run python -m app.evals run --case <ID> --runs 1 --no-judge
   ```

### Counts the documentation states

`test_case_file_shape_and_counts` in `backend/tests/unit/test_eval_cases_file.py` asserts
the totals: all cases, added cases, active chat cases, active pytest cases, playwright
cases and planned cases. When you add a case, update that test, the evaluation section of
[docs/testing.md](docs/testing.md) and the testing section of [README.md](README.md)
together. When you add backend or web tests, update the test counts in the same two
documents.

## Documentation

- Write in plain English with sentence-case headings. Use tables for settings and
  reference material and code blocks for commands.
- Check every command, setting name, default and path against the code before you write
  it down.
- Add a dated entry to [docs/devlog.md](docs/devlog.md) for a significant piece of work,
  with how it was verified. Do not edit earlier entries.

## Reporting security problems

Do not open a public issue for a vulnerability. Follow [SECURITY.md](SECURITY.md).
