"""Run the Mira MCP server over stdio.

    uv run python -m app.mira_mcp

Test it with MCP Inspector:

    npx @modelcontextprotocol/inspector uv --directory backend run python -m app.mira_mcp

Stdout carries the protocol, so all logging goes to stderr. With MIRA_DATABASE_URL set,
quotes and enquiries are saved where staff see them and approved studio revisions are
served; without it, everything stays in this process.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from mcp.server.mcpserver import MCPServer

from app.api.main import build_pool, build_tracing, load_pricing, studio_repo
from app.booking.pg_store import PgQuoteStore, apply_schema
from app.booking.store import InMemoryQuoteStore, QuoteStore
from app.clock import clock_for
from app.config import get_settings
from app.content.catalogue import load_catalogue
from app.mira_mcp.idempotency import (
    IdempotencyStore,
    InMemoryIdempotencyStore,
    PgIdempotencyStore,
)
from app.mira_mcp.server import build_server
from app.mira_mcp.tools import MiraTools
from app.observability.tracing import configure_tracing, get_tracing
from app.studio.service import StudioService

logger = logging.getLogger("app.mira_mcp")


def main() -> None:
    logging.basicConfig(
        stream=sys.stderr, level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    settings = get_settings()
    configure_tracing(build_tracing(settings))
    catalogue = load_catalogue(settings.content_root)
    rate_book, pricing_settings = load_pricing(settings)
    for conflict in catalogue.duration_conflicts(rate_book).values():
        logger.warning("content/rates conflict: %s", conflict.staff_message)
    pool = build_pool(settings)
    store: QuoteStore = PgQuoteStore(pool) if pool is not None else InMemoryQuoteStore()
    idempotency: IdempotencyStore = (
        PgIdempotencyStore(pool) if pool is not None else InMemoryIdempotencyStore()
    )
    studio = StudioService(
        catalogue=catalogue,
        content_root=settings.content_root,
        rate_book=rate_book,
        repo=studio_repo(pool),
    )
    tools = MiraTools(
        catalogue=catalogue,
        rate_book=rate_book,
        store=store,
        idempotency=idempotency,
        clock=clock_for(settings.today),
        pricing_settings=pricing_settings,
    )

    @asynccontextmanager
    async def lifespan(_: MCPServer[Any]) -> AsyncIterator[None]:
        watcher: asyncio.Task[None] | None = None
        if pool is not None:
            await pool.open(wait=True, timeout=30)
            await apply_schema(pool)
            await studio.rebuild()  # the same approved content the website serves
            watcher = asyncio.create_task(studio.watch())  # follow later publishes
        logger.info("Mira MCP ready (durable state: %s)", pool is not None)
        try:
            yield
        finally:
            if watcher is not None:
                watcher.cancel()
            get_tracing().flush()
            if pool is not None:
                await pool.close()

    build_server(tools, lifespan=lifespan).run("stdio")


if __name__ == "__main__":
    main()
