"""FastAPI application: health checks and the Mira agent over AG-UI."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from ag_ui_langgraph import add_langgraph_fastapi_endpoint
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import MemorySaver

from app.agent.agui import PublicMiraAgent
from app.agent.deps import GraphDeps
from app.agent.graph import build_graph
from app.agent.jev import build_jev
from app.agent.runtime import configure_visitors
from app.api.middleware import (
    RequestLimitsMiddleware,
    SecurityHeadersMiddleware,
    TrustedCallerMiddleware,
    token_matches,
)
from app.api.routes_staff import router as staff_router
from app.api.routes_studio import router as studio_router
from app.api.routes_studio import studio_error_handler
from app.api.routes_traveller import router as traveller_router
from app.booking.checkout import CheckoutRepo, CheckoutService, InMemoryCheckoutRepo, PgCheckoutRepo
from app.booking.pg_store import PgQuoteStore, apply_schema, schema_lock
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
from app.rates.models import RateBook, RateSettings
from app.security.sessions import InMemoryStaffSessionStore, PgStaffSessionStore
from app.security.staff import LoginRateLimiter, StaffDirectory, make_user
from app.studio.repo import InMemoryStudioRepo, StudioRepo
from app.studio.service import StudioError, StudioService
from app.visitors.store import InMemoryVisitorStore, PgVisitorStore, VisitorStore

logger = logging.getLogger("mira")


def build_tracing(settings: Settings) -> Tracing:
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


def build_pool(settings: Settings) -> Any | None:
    """Connection pool for the PostgreSQL checkpointer; opened in the app lifespan.

    The saver itself is created in the lifespan because it needs a running event loop.
    """
    if settings.database_url is None:
        logger.warning("MIRA_DATABASE_URL not set: conversation state is in-process only")
        return None
    from psycopg_pool import AsyncConnectionPool

    pool: AsyncConnectionPool[Any] = AsyncConnectionPool(
        conninfo=settings.database_url.get_secret_value(),
        open=False,
        min_size=1,
        max_size=10,
        kwargs=pool_connection_kwargs(),
    )
    return pool


def pool_connection_kwargs() -> dict[str, Any]:
    """Connection settings for the app pool, shared with the PostgreSQL integration tests."""
    from psycopg.rows import dict_row

    return {"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row}


def load_pricing(settings: Settings) -> tuple[RateBook, RateSettings | None]:
    """The rate workbook, plus demo overrides when configured (shared with the MCP server)."""
    rate_book = load_rate_book(settings.workbook_path)
    pricing_settings = None
    if settings.pricing_overrides is not None:
        overrides = load_overrides(settings.pricing_overrides, env=settings.env)
        pricing_settings = overrides.apply(rate_book.settings)
        logger.warning("demo pricing overrides active: %s", overrides.changed_keys())
    return rate_book, pricing_settings


def build_deps(
    settings: Settings,
    catalogue: Any,
    *,
    llm: Any | None = None,
    store: QuoteStore | None = None,
    visitors: VisitorStore | None = None,
    bookings: CheckoutRepo | None = None,
) -> GraphDeps:
    rate_book, pricing_settings = load_pricing(settings)
    return GraphDeps(
        catalogue=catalogue,
        rate_book=rate_book,
        llm=llm if llm is not None else LLMClient(settings),
        clock=clock_for(settings.today),
        store=store or InMemoryQuoteStore(),
        pricing_settings=pricing_settings,
        visitors=visitors or InMemoryVisitorStore(),
        jev=build_jev(settings),
        bookings=bookings,
    )


def studio_repo(pool: Any | None) -> StudioRepo:
    if pool is None:
        return InMemoryStudioRepo()
    from app.studio.pg_repo import PgStudioRepo

    return PgStudioRepo(pool)


def _staff_directory(settings: Settings) -> StaffDirectory:
    users = []
    key = settings.credential_tag_key
    if settings.agent_password is not None:
        users.append(
            make_user("agent", "agent", settings.agent_password.get_secret_value(), tag_key=key)
        )
    if settings.approver_password is not None:
        password = settings.approver_password.get_secret_value()
        users.append(make_user("approver", "approver", password, tag_key=key))
    if not users:
        logger.warning("no staff passwords configured: the staff page is disabled")
    return StaffDirectory(users)


async def validation_error_handler(_: Request, exc: Exception) -> JSONResponse:
    """422 without echoing the submitted values (contact names, emails) back.

    FastAPI's default handler returns each error's ``input`` and ``ctx``, which would put
    personal data into responses and any logs or proxies that keep them.
    """
    assert isinstance(exc, RequestValidationError)
    details = [
        {"type": e.get("type"), "loc": list(e.get("loc", ())), "msg": e.get("msg")}
        for e in exc.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": details})


def create_app(
    settings: Settings | None = None,
    *,
    llm: Any | None = None,
    store: QuoteStore | None = None,
    visitors: VisitorStore | None = None,
) -> FastAPI:
    """Build the app. Tests inject a scripted ``llm`` and inspectable stores."""
    settings = settings or get_settings()
    settings.assert_production_safe()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    configure_tracing(build_tracing(settings))
    catalogue = load_catalogue(settings.content_root)
    pool = build_pool(settings)
    checkpointer: BaseCheckpointSaver[Any] | None = MemorySaver() if pool is None else None
    if store is None:
        store = PgQuoteStore(pool) if pool is not None else InMemoryQuoteStore()
    if visitors is None:
        visitors = PgVisitorStore(pool) if pool is not None else InMemoryVisitorStore()
    configure_visitors(visitors)
    checkout_repo: CheckoutRepo = (
        PgCheckoutRepo(pool) if pool is not None else InMemoryCheckoutRepo()
    )
    deps = build_deps(
        settings, catalogue, llm=llm, store=store, visitors=visitors, bookings=checkout_repo
    )
    for conflict in catalogue.duration_conflicts(deps.rate_book).values():
        logger.warning("content/rates conflict: %s", conflict.staff_message)
    graph = build_graph(deps, checkpointer=checkpointer)
    studio = StudioService(
        catalogue=catalogue,
        content_root=settings.content_root,
        rate_book=deps.rate_book,
        repo=studio_repo(pool),
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        watcher: asyncio.Task[None] | None = None
        if pool is not None:
            from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

            await pool.open(wait=True, timeout=30)
            saver = AsyncPostgresSaver(pool)
            async with schema_lock(pool):  # several workers may boot at once
                await saver.setup()
            await apply_schema(pool)
            graph.checkpointer = saver  # attached before the first request is served
            logger.info("PostgreSQL checkpointer ready")
            await studio.rebuild()  # serve the approved studio revisions, not just the files
            watcher = asyncio.create_task(studio.watch())  # pick up other workers' publishes
        try:
            yield
        finally:
            if watcher is not None:
                watcher.cancel()
            get_tracing().flush()
            if pool is not None:
                await pool.close()

    app = FastAPI(title="Mira", version="0.1.0", docs_url=None, redoc_url=None, lifespan=lifespan)
    app.state.settings = settings
    app.state.store = store
    app.state.visitors = visitors
    app.state.staff = _staff_directory(settings)
    app.state.login_limiter = LoginRateLimiter()
    app.state.staff_sessions = (
        PgStaffSessionStore(pool) if pool is not None else InMemoryStaffSessionStore()
    )
    app.state.checkout = CheckoutService(
        store=store,
        repo=checkout_repo,
        rate_book=deps.rate_book,
        clock=deps.clock,
        pricing_settings=deps.pricing_settings,
        is_public_tour=lambda tour_id: tour_id in deps.public_tour_ids,
    )
    app.include_router(traveller_router)
    app.include_router(staff_router)
    app.state.studio = studio
    app.include_router(studio_router)
    app.add_exception_handler(StudioError, studio_error_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    token = settings.internal_token.get_secret_value() if settings.internal_token else None
    if token is None:
        logger.warning(
            "MIRA_INTERNAL_TOKEN not set: API answers any local caller and trusts no "
            "visitor header (dev only)"
        )
    # Starlette runs the last-added middleware first: headers, then the caller check,
    # then limits (which need the verified visitor and client address).
    app.add_middleware(RequestLimitsMiddleware, settings=settings)
    app.add_middleware(TrustedCallerMiddleware, internal_token=token)
    app.add_middleware(SecurityHeadersMiddleware)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/ready")
    async def ready(request: Request) -> dict[str, object]:
        """Readiness. Details only for the web server (internal token), not the world."""
        if not token_matches(request.headers.get("x-mira-internal"), token):
            return {"status": "ready"}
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
