"""PgQuoteStore against a real PostgreSQL (the Compose app-db).

Runs only when MIRA_TEST_DATABASE_URL is set, e.g.
postgresql://mira:<password>@127.0.0.1:5433/mira
"""

from __future__ import annotations

import asyncio
import os
from datetime import date
from typing import Any

import pytest

from app.api.main import pool_connection_kwargs
from app.booking.pg_store import PgQuoteStore, apply_schema
from app.pricing.engine import price_tour
from app.pricing.models import Party, QuoteRequest, StaffQuote
from app.rates.models import RateBook

DB_URL = os.environ.get("MIRA_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.dataset,
    pytest.mark.skipif(not DB_URL, reason="MIRA_TEST_DATABASE_URL not set"),
]


async def _with_store(fn: Any) -> Any:
    from psycopg_pool import AsyncConnectionPool

    pool: AsyncConnectionPool[Any] = AsyncConnectionPool(
        conninfo=DB_URL or "", open=False, kwargs=pool_connection_kwargs()
    )
    await pool.open(wait=True)
    try:
        await apply_schema(pool)
        return await fn(PgQuoteStore(pool))
    finally:
        await pool.close()


def test_quote_round_trip_with_enquiry_and_staff_workflow(rate_book: RateBook, today: date) -> None:
    quote = price_tour(
        rate_book,
        QuoteRequest(tour_id="T01", start_date=date(2027, 1, 10), party=Party(adults=2)),
        today=today,
    )
    assert isinstance(quote, StaffQuote)

    async def scenario(store: PgQuoteStore) -> None:
        saved = await store.save_quote(thread_ref="s-owner", quote=quote, trace_id="t-1")
        assert saved.enquiry_id
        assert (await store.get_quote(saved.quote_id, thread_ref="s-owner")) is not None
        assert (await store.get_quote(saved.quote_id, thread_ref="s-other")) is None
        staff = await store.get_quote_for_staff(saved.quote_id)
        assert staff is not None
        assert staff.quote.price_usd == quote.price_usd
        assert staff.quote.gross_profit_pct == quote.gross_profit_pct

        enquiry = await store.get_enquiry(saved.enquiry_id)
        assert enquiry is not None
        assert enquiry.kind == "quote"
        assert enquiry.quote_id == saved.quote_id
        noted = await store.add_note(saved.enquiry_id, author="agent", body="Called, keen.")
        assert noted is not None
        assert noted.notes[-1].body == "Called, keen."
        moved = await store.set_status(saved.enquiry_id, "contacted", actor="agent")
        assert moved is not None
        assert moved.status == "contacted"
        listed = await store.list_enquiries(status="contacted")
        assert saved.enquiry_id in {e.enquiry_id for e in listed}
        assert await store.add_note("E-NOPE000000", author="agent", body="x") is None

    asyncio.run(_with_store(scenario))


def test_open_enquiry_ids_skip_closed_and_other_reasons(rate_book: RateBook, today: date) -> None:
    quote = price_tour(
        rate_book,
        QuoteRequest(tour_id="T01", start_date=date(2027, 1, 10), party=Party(adults=2)),
        today=today,
    )
    assert isinstance(quote, StaffQuote)

    async def scenario(store: PgQuoteStore) -> None:
        saved = await store.save_quote(thread_ref="s-owner", quote=quote, trace_id=None)

        async def flag(reason: str) -> str:
            enquiry = await store.save_enquiry(
                thread_ref="s-owner",
                kind="booking_help",
                reason=reason,
                staff_flag=True,
                summary={},
                trace_id=None,
                quote_id=saved.quote_id,
            )
            return enquiry.enquiry_id

        first = await flag("booking_failed_after_payment")
        second = await flag("booking_failed_after_payment")
        await flag("revalidation:expired_rate")
        await store.set_status(second, "won", actor="system")
        found = await store.open_enquiry_ids(saved.quote_id, reason="booking_failed_after_payment")
        assert found == [first]

    asyncio.run(_with_store(scenario))
