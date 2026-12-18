# Mira backend

The Python side of Mira: the FastAPI API, the LangGraph agent served over AG-UI, the rate
workbook import and pricing engine, the content catalogue, the staff and studio services,
the MCP server and the evaluation harness. It needs Python 3.12 and
[uv](https://docs.astral.sh/uv/).

For the full picture, see the [main README](../README.md) and
[docs/architecture.md](../docs/architecture.md).

## Run it

From this folder:

```bash
uv sync --frozen
MIRA_TRACING=false uv run uvicorn app.api.main:create_app --factory --port 8123 --reload
```

`make api` from the repository root runs the same command. Settings are read from the
environment and from the `.env` file at the repository root, all with the `MIRA_` prefix
except the model and Langfuse keys. Without `MIRA_DATABASE_URL`, stores are kept in memory.
See [docs/configuration.md](../docs/configuration.md).

Other entry points:

```bash
uv run python -m app.mira_mcp                 # MCP server over stdio
uv run python -m app.evals run --help  # evaluation suite options (a real run calls the model)
```

## Check it

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy app
uv run pytest -q
```

The tests never call a model. PostgreSQL tests run only when `MIRA_TEST_DATABASE_URL` is
set. See [docs/testing.md](../docs/testing.md) and [CONTRIBUTING.md](../CONTRIBUTING.md).

## Layout

| Path | Contents |
|---|---|
| `app/api/` | App factory (`main.py`), middleware, and the traveller, staff and studio routes |
| `app/agent/` | LangGraph graph, router, nodes, guardrails, output guard, planner, AG-UI wiring and recovery |
| `app/pricing/` | The deterministic pricing engine and the demo-only pricing overrides |
| `app/rates/` | Reads and validates the rate workbook without changing it |
| `app/content/` | Parses, curates and searches the content pages |
| `app/booking/` | Quote store and mock checkout, in memory and in PostgreSQL |
| `app/studio/` | Content studio: revisions, automated checks and publishing |
| `app/security/` | Staff sessions, signed tokens, caller context and rate limits |
| `app/visitors/` | Thread ownership, returning-visitor profiles and consent |
| `app/ui/` | The A2UI card catalogue in Pydantic |
| `app/llm/` | Model client with fallback and token usage |
| `app/observability/` | Langfuse tracing and redaction |
| `app/mira_mcp/` | MCP server and its tools |
| `app/evals/` | Evaluation runner, checks, judge, reports and calibration |
| `app/dataset/` | Dataset manifest used by the integrity test |
| `app/db/schema.sql` | PostgreSQL schema, applied and upgraded on start-up |
| `app/config.py` | All settings |
| `app/clock.py` | Injectable booking clock, so "today" can be fixed |
| `tests/` | `unit/`, `integration/`, `support/` (fake model and helpers) and `fixtures/` |

## Docker

```bash
docker build -t mira-api .
```

The image runs `uvicorn app.api.main:create_app --factory` on port 8123 and checks
`/health`. The dataset is not copied into the image: Compose mounts it read-only at
`/data/dataset`, which `MIRA_DATASET_ROOT` points to. See
[docs/deployment.md](../docs/deployment.md).

## Related documents

- [API reference](../docs/api.md)
- [Operations](../docs/operations.md)
- [Troubleshooting](../docs/troubleshooting.md)
