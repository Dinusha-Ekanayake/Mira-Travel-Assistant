"""FastAPI application: health checks and the Mira agent over AG-UI."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from ag_ui_langgraph import add_langgraph_fastapi_endpoint
from fastapi import FastAPI
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import MemorySaver

from app.agent.agui import PublicMiraAgent
from app.agent.deps import GraphDeps
from app.agent.graph import build_graph
from app.booking.pg_store import PgQuoteStore, apply_schema
from app.booking.store import InMemoryQuoteStore, QuoteStore
from app.clock import clock_for
from app.config import Settings, get_settings
from app.content.catalogue import load_catalogue
from app.llm.client import LLMClient
from app.observability.tracing import (
    Tracing,
    build_langfuse_tracing,
    configure_tracing,
    get_tracing,
)
from app.pricing.overrides import load_overrides
from app.rates.loader import load_rate_book

logger = logging.getLogger("mira")


def _build_tracing(settings: Settings) -> Tracing:
    if not settings.tracing_enabled:
        logger.info("tracing disabled (MIRA_TRACING=false)")
        return Tracing()
    if not (settings.langfuse_public_key and settings.langfuse_secret_key):
        logger.info("tracing disabled: Langfuse keys are not configured")
        return Tracing()
    return build_langfuse_tracing(
        public_key=settings.langfuse_public_key,
        secret_key=settings.langfuse_secret_key.get_secret_value(),
        base_url=settings.langfuse_base_url,
        environment=settings.env,
        ui_url=settings.langfuse_ui_url,
        project_id=settings.langfuse_project_id,
    )


def _build_pool(settings: Settings) -> Any | None:
    """Connection pool for the PostgreSQL checkpointer; opened in the app lifespan.

    The saver itself is created in the lifespan because it needs a running event loop.
    """
    if settings.database_url is None:
        logger.warning("MIRA_DATABASE_URL not set: conversation state is in-process only")
        return None
    from psycopg.rows import dict_row
    from psycopg_pool import AsyncConnectionPool

    pool: AsyncConnectionPool[Any] = AsyncConnectionPool(
        conninfo=settings.database_url.get_secret_value(),
        open=False,
        min_size=1,
        max_size=10,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
    )
    return pool


def build_deps(
    settings: Settings,
    catalogue: Any,
    *,
    llm: Any | None = None,
    store: QuoteStore | None = None,
) -> GraphDeps:
    rate_book = load_rate_book(settings.workbook_path)
    pricing_settings = None
    if settings.pricing_overrides is not None:
        overrides = load_overrides(settings.pricing_overrides, env=settings.env)
        pricing_settings = overrides.apply(rate_book.settings)
        logger.warning("demo pricing overrides active: %s", overrides.changed_keys())
    return GraphDeps(
        catalogue=catalogue,
        rate_book=rate_book,
        llm=llm if llm is not None else LLMClient(settings),
        clock=clock_for(settings.today),
        store=store or InMemoryQuoteStore(),
        pricing_settings=pricing_settings,
    )


def create_app(
    settings: Settings | None = None,
    *,
    llm: Any | None = None,
    store: QuoteStore | None = None,
) -> FastAPI:
    """Build the app. Tests inject a scripted ``llm`` and an inspectable ``store``."""
    settings = settings or get_settings()
    configure_tracing(_build_tracing(settings))
    catalogue = load_catalogue(settings.content_root)
    pool = _build_pool(settings)
    checkpointer: BaseCheckpointSaver[Any] | None = MemorySaver() if pool is None else None
    if store is None and pool is not None:
        store = PgQuoteStore(pool)
    deps = build_deps(settings, catalogue, llm=llm, store=store)
    graph = build_graph(deps, checkpointer=checkpointer)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if pool is not None:
            from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

            await pool.open(wait=True, timeout=30)
            saver = AsyncPostgresSaver(pool)
            await saver.setup()
            await apply_schema(pool)
            graph.checkpointer = saver  # attached before the first request is served
            logger.info("PostgreSQL checkpointer ready")
        try:
            yield
        finally:
            get_tracing().flush()
            if pool is not None:
                await pool.close()

    app = FastAPI(title="Mira", version="0.1.0", docs_url=None, redoc_url=None, lifespan=lifespan)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/ready")
    async def ready() -> dict[str, object]:
        return {
            "status": "ready",
            "public_documents": len(catalogue.public_documents()),
            "durable_state": pool is not None,
            "tracing": get_tracing().enabled,
        }

    add_langgraph_fastapi_endpoint(
        app=app,
        agent=PublicMiraAgent(
            name="mira",
            description="Mira, the Ceylon Compass Holidays travel assistant.",
            graph=graph,
        ),
        path="/agent",
    )
    return app


app = create_app()
