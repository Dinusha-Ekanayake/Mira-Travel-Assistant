"""Mira MCP server over the real MCP protocol (in-process client).

MCP-QUOTE-PARITY: S02 through MCP equals the price card the website streams.
MCP-ENQUIRY: enquiries need confirmation, are idempotent and stay with their caller.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Coroutine
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from app.api.main import create_app
from app.booking.store import InMemoryQuoteStore
from app.clock import clock_for
from app.content.catalogue import load_catalogue
from app.mira_mcp.idempotency import InMemoryIdempotencyStore
from app.mira_mcp.server import build_server
from app.mira_mcp.tools import MiraTools
from app.rates.models import RateBook
from tests.integration.test_agui_stream import QUICK, _components, _router, _run, _settings
from tests.support.fake_llm import FakeLLM

pytestmark = pytest.mark.dataset
TODAY = date(2026, 11, 19)


def run[T](coro: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coro)


@pytest.fixture
def store() -> InMemoryQuoteStore:
    return InMemoryQuoteStore()


@pytest.fixture
def tools(dataset_root: Path, rate_book: RateBook, store: InMemoryQuoteStore) -> MiraTools:
    return MiraTools(
        catalogue=load_catalogue(dataset_root / "content"),
        rate_book=rate_book,
        store=store,
        idempotency=InMemoryIdempotencyStore(),
        clock=clock_for(TODAY),
    )


async def _call(tools: MiraTools, name: str, args: dict[str, Any], principal: str = "local") -> Any:
    async with Client(build_server(tools, principal=principal)) as client:
        return await client.call_tool(name, args)


def _ok(result: Any) -> dict[str, Any]:
    assert not result.is_error, result.content
    content: dict[str, Any] = result.structured_content
    return content


def test_lists_three_tools_with_honest_hints(tools: MiraTools) -> None:
    async def listing() -> Any:
        async with Client(build_server(tools)) as client:
            return await client.list_tools()

    listed = {t.name: t for t in run(listing()).tools}
    assert set(listed) == {"search_tours", "get_quote", "create_enquiry"}
    assert listed["search_tours"].annotations.read_only_hint is True
    assert listed["create_enquiry"].annotations.idempotent_hint is True
    assert "contact" not in str(listed["create_enquiry"].input_schema).lower()


def test_search_returns_published_tours_with_citations_and_no_prices(tools: MiraTools) -> None:
    found = _ok(run(_call(tools, "search_tours", {"query": "Jaffna Nallur Delft islands north"})))
    ids = [t["tour_id"] for t in found["tours"]]
    assert "T15" not in ids  # the Jaffna draft is never searchable
    whales = _ok(run(_call(tools, "search_tours", {"query": "whale watching Mirissa"})))
    assert whales["tours"][0]["tour_id"] == "T05"
    assert all(c["source_id"].startswith(("T05#", "D08#")) for c in whales["tours"][0]["citations"])
    text = str(whales)
    assert "USD" not in text
    assert "teaser" not in text
    early_bird = _ok(
        run(_call(tools, "search_tours", {"query": "winter early-bird popular stays"}))
    )
    assert "T14" not in [t["tour_id"] for t in early_bird["tours"]]


def test_s02_quote_matches_the_website_price_card(
    tools: MiraTools, store: InMemoryQuoteStore
) -> None:
    # MCP-QUOTE-PARITY: same pricing function, same projection, same saved staff record.
    web = TestClient(create_app(_settings(), llm=FakeLLM({"router": _router})))
    events = _run(web, f"t-{uuid.uuid4().hex}", [{"id": "u1", "role": "user", "content": QUICK}])
    card = next(c for c in _components(events) if c["component"] == "PriceBreakdown")

    args = {"tour_id": "T01", "start_date": "2027-01-10", "adults": 2, "child_ages": []}
    quote = _ok(run(_call(tools, "get_quote", args)))
    assert quote["status"] == "quoted"
    assert (quote["price_usd"], quote["deposit_usd"]) == (315, 315)
    for mcp_key, web_key in (
        ("price_usd", "priceUsd"),
        ("deposit_usd", "depositUsd"),
        ("balance_usd", "balanceUsd"),
        ("payment_terms", "paymentTerms"),
        ("start_date", "startDate"),
        ("end_date", "endDate"),
        ("travellers", "travellers"),
        ("tour_name", "tourName"),
    ):
        assert quote[mcp_key] == card[web_key], mcp_key
    saved = store.quotes[quote["quote_id"]]  # saved for staff, with cost and margin
    assert str(saved.quote.gross_profit_pct) == "30.16"
    assert "cost" not in str(quote).lower()


def test_quote_hands_off_without_a_price_and_flags_staff(
    tools: MiraTools, store: InMemoryQuoteStore
) -> None:
    args = {"tour_id": "T11", "start_date": "2027-01-20", "adults": 2}
    result = _ok(run(_call(tools, "get_quote", args)))
    assert result["status"] == "specialist"
    assert result["price_usd"] is None
    enquiry = store.enquiries[result["enquiry_reference"]]
    assert enquiry.staff_flag
    assert enquiry.summary["channel"] == "mcp"


def test_drafts_and_bad_input_are_tool_errors(tools: MiraTools) -> None:
    draft = run(
        _call(tools, "get_quote", {"tour_id": "T15", "start_date": "2027-02-10", "adults": 2})
    )
    assert draft.is_error
    assert "not a published tour" in draft.content[0].text
    past = _ok(
        run(_call(tools, "get_quote", {"tour_id": "T01", "start_date": "2026-11-01", "adults": 2}))
    )
    assert past["status"] == "needs_input"
    assert run(
        _call(tools, "get_quote", {"tour_id": "../x", "start_date": "2027-01-10", "adults": 2})
    ).is_error


def test_enquiry_needs_confirmation_and_is_idempotent(
    tools: MiraTools, store: InMemoryQuoteStore
) -> None:
    # MCP-ENQUIRY
    quote = _ok(
        run(_call(tools, "get_quote", {"tour_id": "T01", "start_date": "2027-01-10", "adults": 2}))
    )
    base = {"quote_id": quote["quote_id"], "idempotency_key": "key-" + uuid.uuid4().hex}
    unconfirmed = run(_call(tools, "create_enquiry", {**base, "confirm": False}))
    assert unconfirmed.is_error
    first = _ok(run(_call(tools, "create_enquiry", {**base, "confirm": True})))
    again = _ok(run(_call(tools, "create_enquiry", {**base, "confirm": True})))
    assert first["enquiry_reference"] == again["enquiry_reference"]
    assert again["replayed"] is True
    mcp_enquiries = [e for e in store.enquiries.values() if e.reason == "mcp_enquiry"]
    assert len(mcp_enquiries) == 1  # the retry created nothing
    assert mcp_enquiries[0].quote_id == quote["quote_id"]
    changed = run(_call(tools, "create_enquiry", {**base, "confirm": True, "note": "different"}))
    assert changed.is_error  # same key, different request


def test_another_caller_cannot_use_my_quote(tools: MiraTools) -> None:
    quote = _ok(
        run(_call(tools, "get_quote", {"tour_id": "T01", "start_date": "2027-01-10", "adults": 2}))
    )
    args = {"quote_id": quote["quote_id"], "idempotency_key": "other-caller-1", "confirm": True}
    stolen = run(_call(tools, "create_enquiry", args, principal="someone-else"))
    assert stolen.is_error
    assert "No quote with that reference" in stolen.content[0].text


def test_enquiry_about_a_tour_and_dates(tools: MiraTools, store: InMemoryQuoteStore) -> None:
    args = {
        "confirm": True,
        "idempotency_key": "trip-" + uuid.uuid4().hex,
        "tour_id": "T08",
        "start_date": "2027-03-01",
        "adults": 2,
        "child_ages": [9],
        "note": "Interested in a private guide.",
    }
    result = _ok(run(_call(tools, "create_enquiry", args)))
    enquiry = store.enquiries[result["enquiry_reference"]]
    assert enquiry.kind == "custom_trip"
    assert enquiry.summary["travellers"] == "2 adults, 1 child (aged 9)"
    partial = run(_call(tools, "create_enquiry", {**args, "idempotency_key": "trip-partial-1",
                                                   "adults": None}))  # fmt: skip
    assert partial.is_error


def test_the_real_stdio_server_starts_and_quotes() -> None:
    """Launch `python -m app.mira_mcp` exactly as MCP Inspector would (no database)."""
    import sys

    from mcp import StdioServerParameters

    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "app.mira_mcp"],
        cwd=Path(__file__).resolve().parents[2],
        env={"MIRA_DATABASE_URL": "", "MIRA_TRACING": "false", "MIRA_TODAY": "2026-11-19"},
    )

    async def session() -> Any:
        async with Client(params) as client:
            names = {t.name for t in (await client.list_tools()).tools}
            quote = await client.call_tool(
                "get_quote", {"tour_id": "T01", "start_date": "2027-01-10", "adults": 2}
            )
            return names, quote

    names, quote = run(session())
    assert names == {"search_tours", "get_quote", "create_enquiry"}
    assert _ok(quote)["price_usd"] == 315


@pytest.mark.parametrize(
    "note",
    [
        "Please email me at traveller@example.org",
        "Call +94 77 123 4567 after 6pm",
        "my number is (020) 7946-0000",
        "whatsapp 0771234567",
    ],
)
def test_enquiry_notes_with_contact_details_are_refused(
    tools: MiraTools, store: InMemoryQuoteStore, note: str
) -> None:
    # Decision: no contact details through MCP (no consent or retention controls there).
    args = {
        "confirm": True,
        "idempotency_key": "contact-" + uuid.uuid4().hex,
        "tour_id": "T08",
        "start_date": "2027-03-01",
        "adults": 2,
        "note": note,
    }
    result = run(_call(tools, "create_enquiry", args))
    assert result.is_error
    assert "email addresses or phone numbers" in result.content[0].text
    assert not [e for e in store.enquiries.values() if e.reason == "mcp_enquiry"]


@pytest.mark.parametrize(
    "note",
    ["Arriving 2027-03-01, leaving 10/03/2027", "Two rooms, 3 nights, budget 2500 USD", "   "],
)
def test_enquiry_notes_with_dates_and_numbers_are_accepted(
    tools: MiraTools, store: InMemoryQuoteStore, note: str
) -> None:
    args = {
        "confirm": True,
        "idempotency_key": "plain-" + uuid.uuid4().hex,
        "tour_id": "T08",
        "start_date": "2027-03-01",
        "adults": 2,
        "note": note,
    }
    result = _ok(run(_call(tools, "create_enquiry", args)))
    summary = store.enquiries[result["enquiry_reference"]].summary
    assert summary.get("note") == (note.strip() or None)
