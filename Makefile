# Common developer tasks. Run `make help` for the list.
.DEFAULT_GOAL := help
.PHONY: help setup env api web mcp check check-backend check-web test e2e eval up up-lite down clean

help: ## Show this help
	@awk 'BEGIN {FS = ":.*## "} /^[a-zA-Z_-]+:.*## / {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

env: ## Generate local secrets into .env (never overwrites existing values)
	python3 scripts/bootstrap_env.py

setup: env ## Install backend and web dependencies from the lock files
	cd backend && uv sync --frozen
	cd web && npm ci --no-audit --no-fund

api: ## Run the API on :8123 (in-memory unless MIRA_DATABASE_URL is set)
	cd backend && MIRA_TRACING=false uv run uvicorn app.api.main:create_app --factory --port 8123 --reload

web: ## Run the web app on :3100
	cd web && npm run dev

mcp: ## Open the Mira MCP server in MCP Inspector
	npx @modelcontextprotocol/inspector uv --directory backend run python -m app.mira_mcp

check-backend: ## Lint, format check, type check and test the backend
	cd backend && uv run ruff check . && uv run ruff format --check . && uv run mypy app && uv run pytest -q

check-web: ## Lint, type check and build the web app
	cd web && npm run lint && npm run typecheck && npm run build

check: check-backend check-web ## Run every check that CI runs

test: ## Backend tests with coverage
	cd backend && uv run pytest -q --cov --cov-report=term-missing:skip-covered

e2e: ## Browser journeys (needs the API and web running, and a model key)
	cd web && npx playwright test

eval: ## Run the evaluation suite in Docker (real model calls: needs a key and costs money)
	mkdir -p reports
	MIRA_UID=$$(id -u) MIRA_GID=$$(id -g) \
	MIRA_GIT_COMMIT=$$(git rev-parse --short HEAD 2>/dev/null) \
	MIRA_GIT_CLEAN=$$(if s=$$(git status --porcelain 2>/dev/null); then test -z "$$s" && echo true || echo false; fi) \
	docker compose run --rm --build eval $(EVAL_ARGS)

up: ## Start the full stack with Docker Compose, tracing included
	docker compose up --build

up-lite: ## Start the stack without the Langfuse tracing services
	COMPOSE_PROFILES= docker compose up --build

down: ## Stop the Docker Compose stack
	docker compose down

clean: ## Remove local build and test output
	rm -rf web/.next web/test-results web/playwright-report backend/.pytest_cache backend/.mypy_cache backend/.ruff_cache backend/.coverage
