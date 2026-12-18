# Mira API: FastAPI + LangGraph, installed from the uv lockfile (no dev tools).
# The code keeps the repository's backend/ layout under /srv/mira, so the app's
# REPO_ROOT is /srv/mira: an optional .env, evals/ and reports/ resolve there, never at
# the filesystem root. Settings normally come from the environment (see compose.yaml).
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

COPY --from=ghcr.io/astral-sh/uv:0.11.28 /uv /bin/uv

WORKDIR /srv/mira/backend
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY app ./app
RUN uv sync --frozen --no-dev

RUN useradd --create-home --uid 10001 mira

ENV PATH="/srv/mira/backend/.venv/bin:$PATH" \
    MIRA_DATASET_ROOT=/data/dataset

# Evaluation suite (`docker compose run --rm eval`): adds pytest for the suite's
# pytest-mode cases. Built only when asked for with `target: eval`.
FROM base AS eval
RUN uv sync --frozen
COPY tests ./tests
USER mira

# The API image (the default target).
FROM base AS runtime
USER mira
EXPOSE 8123
HEALTHCHECK --interval=10s --timeout=3s --start-period=20s --retries=5 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8123/health', timeout=2)"

CMD ["uvicorn", "app.api.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8123", "--no-server-header"]
