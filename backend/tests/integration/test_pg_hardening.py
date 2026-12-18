"""PostgreSQL: checkout races, staff sessions and schema startup on fresh and older databases.

Runs only when MIRA_TEST_DATABASE_URL is set.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from app.api.main import pool_connection_kwargs
from app.booking.checkout import CheckoutRequest, CheckoutService, Contact, PgCheckoutRepo
from app.booking.pg_store import SCHEMA_VERSION, PgQuoteStore, SchemaVersionError, apply_schema
from app.clock import FixedClock
from app.pricing.engine import price_tour
from app.pricing.models import Party, QuoteRequest, StaffQuote
from app.rates.models import RateBook
from app.security.sessions import PgStaffSessionStore

DB_URL = os.environ.get("MIRA_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.dataset,
    pytest.mark.skipif(not DB_URL, reason="MIRA_TEST_DATABASE_URL not set"),
]
OLD_SCHEMA = Path(__file__).resolve().parents[1] / "fixtures" / "schema_v1.sql"
CONTACT = Contact(name="Test Traveller", email="traveller@example.org")


@asynccontextmanager
async def _pool(search_path: str | None = None) -> AsyncIterator[Any]:
    from psycopg_pool import AsyncConnectionPool

    kwargs = pool_connection_kwargs()
    if search_path:
        kwargs["options"] = f"-c search_path={search_path}"
    pool: AsyncConnectionPool[Any] = AsyncConnectionPool(
        conninfo=DB_URL or "", open=False, min_size=1, max_size=8, kwargs=kwargs
    )
    await pool.open(wait=True)
    try:
        yield pool
    finally:
        await pool.close()


@asynccontextmanager
async def _scratch_schema() -> AsyncIterator[str]:
    """A throwaway PostgreSQL schema standing in for a fresh database."""
    name = f"t_{uuid.uuid4().hex[:12]}"
    async with _pool() as admin:
        async with admin.connection() as conn:
            await conn.execute(f"CREATE SCHEMA {name}")  # generated name, not input
        try:
            yield name
        finally:
            async with admin.connection() as conn:
                await conn.execute(f"DROP SCHEMA {name} CASCADE")


def _run(fn: Callable[[], Awaitable[Any]]) -> Any:
    return asyncio.run(fn())


def _quote(rate_book: RateBook) -> StaffQuote:
    quote = price_tour(
        rate_book,
        QuoteRequest(tour_id="T09", start_date=date(2027, 5, 3), party=Party(adults=2)),
        today=date(2026, 11, 19),
    )
    assert isinstance(quote, StaffQuote)
    return quote


def _request(quote_id: str, method: str, key: str | None = None) -> CheckoutRequest:
    return CheckoutRequest(
        quote_id=quote_id,
        contact=CONTACT,
        method=method,  # type: ignore[arg-type]
        idempotency_key=key or uuid.uuid4().hex,
    )


async def _paid_rows(pool: Any, quote_id: str) -> list[dict[str, Any]]:
    async with pool.connection() as conn:
        cur = await conn.execute(
            "SELECT * FROM checkouts WHERE quote_id = %s AND payment_state = 'paid'", (quote_id,)
        )
        return list(await cur.fetchall())


def test_pg_checkout_never_charges_a_quote_twice(rate_book: RateBook) -> None:
    async def scenario() -> None:
        async with _pool() as pool:
            await apply_schema(pool)
            store = PgQuoteStore(pool)
            service = CheckoutService(
                store=store,
                repo=PgCheckoutRepo(pool),
                rate_book=rate_book,
                clock=FixedClock(date(2026, 11, 19)),
            )
            owner = f"o-{uuid.uuid4().hex[:12]}"

            # Booking fails after payment, then the browser retries with a new key.
            saved = await store.save_quote(thread_ref=owner, quote=_quote(rate_book), trace_id=None)
            failed = await service.checkout(
                _request(saved.quote_id, "test-booking-fails"), owner=owner
            )
            assert failed.status == "booking_failed"  # simulated on the first try in PG too
            retry = await service.checkout(_request(saved.quote_id, "test-approve"), owner=owner)
            assert retry.status == "confirmed"
            assert len(await _paid_rows(pool, saved.quote_id)) == 1

            # Concurrent requests, same key and different keys: one payment each quote.
            for same_key in (True, False):
                saved = await store.save_quote(
                    thread_ref=owner, quote=_quote(rate_book), trace_id=None
                )
                key = uuid.uuid4().hex
                results = await asyncio.gather(
                    *(
                        service.checkout(
                            _request(saved.quote_id, "test-approve", key if same_key else None),
                            owner=owner,
                        )
                        for _ in range(6)
                    )
                )
                assert {r.status for r in results} == {"confirmed"}, results
                assert len({r.booking_ref for r in results}) == 1
                assert len(await _paid_rows(pool, saved.quote_id)) == 1

            # The database itself refuses a second open payment for a quote.
            import psycopg

            async with pool.connection() as conn:
                with pytest.raises(psycopg.errors.UniqueViolation):
                    await conn.execute(
                        "INSERT INTO checkouts (checkout_id, quote_id, thread_ref,"
                        " idempotency_key, payment_state, booking_state, amount_usd, method)"
                        " VALUES (%s, %s, %s, %s, 'pending', 'pending', 1, 'test-approve')",
                        (f"C-{uuid.uuid4().hex[:10]}", saved.quote_id, owner, uuid.uuid4().hex),
                    )
                with pytest.raises(psycopg.errors.CheckViolation):
                    await conn.execute(
                        "INSERT INTO checkouts (checkout_id, quote_id, thread_ref,"
                        " idempotency_key, payment_state, booking_state, amount_usd, method)"
                        " VALUES (%s, %s, %s, %s, 'declined', 'pending', 1, 'real-card')",
                        (f"C-{uuid.uuid4().hex[:10]}", saved.quote_id, owner, uuid.uuid4().hex),
                    )

    _run(scenario)


def test_pg_staff_sessions_round_trip_and_revoke() -> None:
    async def scenario() -> None:
        async with _pool() as pool:
            await apply_schema(pool)
            sessions = PgStaffSessionStore(pool)
            live = await sessions.create(
                username="agent", role="agent", credential_tag="tag", ttl_seconds=60
            )
            got = await sessions.get(live.session_id)
            assert got is not None
            assert (got.username, got.role, got.credential_tag) == ("agent", "agent", "tag")
            await sessions.revoke(live.session_id)
            assert await sessions.get(live.session_id) is None
            expired = await sessions.create(
                username="agent", role="agent", credential_tag="tag", ttl_seconds=-1
            )
            assert await sessions.get(expired.session_id) is None

    _run(scenario)


def test_schema_applies_to_a_fresh_database_concurrently() -> None:
    async def scenario() -> None:
        async with _scratch_schema() as name, _pool(name) as a, _pool(name) as b:
            # API and MCP server booting at the same moment.
            await asyncio.gather(apply_schema(a), apply_schema(b), apply_schema(a))
            async with a.connection() as conn:
                version = await (
                    await conn.execute("SELECT max(version) AS v FROM schema_migrations")
                ).fetchone()
                indexes = {
                    r["indexname"]
                    for r in await (
                        await conn.execute(
                            "SELECT indexname FROM pg_indexes WHERE schemaname = %s", (name,)
                        )
                    ).fetchall()
                }
            assert version is not None
            assert version["v"] == SCHEMA_VERSION
            assert {
                "checkouts_one_open_payment",
                "checkouts_quote_idx",
                "enquiries_quote_idx",
                "enquiry_notes_enquiry_idx",
            } <= indexes

    _run(scenario)


def test_schema_upgrades_an_existing_database_with_data(rate_book: RateBook) -> None:
    async def scenario() -> None:
        async with _scratch_schema() as name, _pool(name) as pool:
            async with pool.connection() as conn:
                await conn.execute(OLD_SCHEMA.read_text(encoding="utf-8"), prepare=False)
            store = PgQuoteStore(pool)
            saved = await store.save_quote(thread_ref="o-x", quote=_quote(rate_book), trace_id=None)
            async with pool.connection() as conn:
                for _ in range(2):  # the double charge the old code allowed
                    await conn.execute(
                        "INSERT INTO checkouts (checkout_id, quote_id, thread_ref,"
                        " idempotency_key, payment_state, booking_state, amount_usd)"
                        " VALUES (%s, %s, 'o-x', %s, 'paid', 'failed', 532)",
                        (f"C-{uuid.uuid4().hex[:10]}", saved.quote_id, uuid.uuid4().hex),
                    )
            await apply_schema(pool)  # starts, and reports the duplicates instead
            await apply_schema(pool)  # and stays idempotent
            async with pool.connection() as conn:
                await conn.execute(
                    "DELETE FROM checkouts WHERE quote_id = %s AND checkout_id IN"
                    " (SELECT checkout_id FROM checkouts WHERE quote_id = %s LIMIT 1)",
                    (saved.quote_id, saved.quote_id),
                )
            await apply_schema(pool)  # once resolved, the index is created
            async with pool.connection() as conn:
                row = await (
                    await conn.execute(
                        "SELECT 1 FROM pg_indexes WHERE schemaname = %s"
                        " AND indexname = 'checkouts_one_open_payment'",
                        (name,),
                    )
                ).fetchone()
            assert row is not None

    _run(scenario)


def test_an_older_build_refuses_a_newer_schema() -> None:
    async def scenario() -> None:
        async with _scratch_schema() as name, _pool(name) as pool:
            await apply_schema(pool)
            async with pool.connection() as conn:
                await conn.execute(
                    "INSERT INTO schema_migrations (version) VALUES (%s)", (SCHEMA_VERSION + 1,)
                )
            with pytest.raises(SchemaVersionError, match="newer than this build"):
                await apply_schema(pool)

    _run(scenario)
