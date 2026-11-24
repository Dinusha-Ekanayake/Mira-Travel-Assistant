"""RETURN-STALE-QUOTE (R2): a returning visitor's saved quote is re-checked on a later day.

Two app instances share one quote store and one visitor store, as two deployments of
the same service would share PostgreSQL. The second runs on a later booking date.
"""

from __future__ import annotations

import uuid
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.agent.nodes import memory
from app.agent.router import Intent
from app.api.main import create_app
from app.booking.store import InMemoryQuoteStore
from app.config import Settings
from app.pricing.models import NoPrice, NoPriceReason
from app.visitors.store import InMemoryVisitorStore
from tests.integration.test_api_security import TOKEN, _cards, _run, _visitor
from tests.support.fake_llm import FakeLLM, router_output

pytestmark = pytest.mark.dataset

QUICK = "Price for the Sigiriya day tour for 2 adults on 10 January 2027?"
SCRIPT = {
    QUICK: router_output(Intent.QUOTE, tour_id="T01", adults=2, date_text="10 January 2027"),
    "Hello again": router_output(Intent.GREETING),
}


class Shared:
    def __init__(self) -> None:
        self.store = InMemoryQuoteStore()
        self.visitors = InMemoryVisitorStore()

    def app(self, today: date, overrides: Path | None = None) -> TestClient:
        settings = Settings(
            _env_file=None,
            today=today,
            tracing_enabled=False,
            internal_token=SecretStr(TOKEN),
            session_secret=SecretStr("s" * 40),
            pricing_overrides=overrides,
            env="demo" if overrides else "dev",
        )
        llm = FakeLLM({"router": lambda t: SCRIPT.get(t, router_output(Intent.UNCLEAR))})
        return TestClient(create_app(settings, llm=llm, store=self.store, visitors=self.visitors))


def _visit(client: TestClient, text: str, visitor: str) -> tuple[str, list[dict[str, Any]]]:
    events = _run(client, f"t-{uuid.uuid4().hex}", text, visitor)
    reply = "".join(e["delta"] for e in events if e["type"] == "TEXT_MESSAGE_CONTENT")
    return reply, events


def _first_quote(shared: Shared, visitor: str) -> str:
    _, events = _visit(shared.app(date(2026, 11, 19)), QUICK, visitor)
    quote_id: str = _cards(events, "PriceBreakdown")[0]["quoteId"]
    return quote_id


def test_unchanged_quote_still_stands_a_month_later() -> None:
    shared, visitor = Shared(), _visitor()
    original = _first_quote(shared, visitor)
    reply, events = _visit(shared.app(date(2026, 12, 20)), "Hello again", visitor)
    assert "still stands" in reply
    assert _cards(events, "PriceBreakdown")[0]["quoteId"] == original


def test_changed_rates_give_a_new_labelled_quote(tmp_path: Path) -> None:
    shared, visitor = Shared(), _visitor()
    original = _first_quote(shared, visitor)
    overrides = tmp_path / "pricing_overrides.yaml"
    overrides.write_text('day_tour_margin: "0.25"\n', encoding="utf-8")
    reply, events = _visit(shared.app(date(2026, 12, 20), overrides), "Hello again", visitor)
    assert "rates have changed" in reply
    card = _cards(events, "PriceBreakdown")[0]
    assert card["quoteId"] != original
    assert (card["priceUsd"], card["depositUsd"]) == (295, 295)


def test_passed_trip_date_asks_for_a_new_date_not_a_specialist() -> None:
    shared, visitor = Shared(), _visitor()
    _first_quote(shared, visitor)
    reply, events = _visit(shared.app(date(2027, 1, 12)), "Hello again", visitor)
    assert "has passed" in reply
    assert "specialist" not in reply
    assert not _cards(events, "PriceBreakdown")  # the old price is not offered again
    assert not [e for e in shared.store.enquiries.values() if e.kind == "no_price"]


def test_unconfirmable_quote_is_handed_to_staff_with_a_record(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shared, visitor = Shared(), _visitor()
    original = _first_quote(shared, visitor)

    def unavailable(_book: Any, request: Any, **_: Any) -> NoPrice:
        return NoPrice(
            reason=NoPriceReason.RATE_NOT_FOUND,
            staff_flag=True,
            staff_detail="Hotels!12 removed",
            traveller_message="A specialist needs to confirm this price.",
            request=request,
        )

    later = shared.app(date(2026, 12, 20))
    monkeypatch.setattr(memory, "price_tour", unavailable)
    reply, events = _visit(later, "Hello again", visitor)
    assert "specialist" in reply
    assert not _cards(events, "PriceBreakdown")
    notice = _cards(events, "HandoffNotice")[0]
    flagged = shared.store.enquiries[notice["reference"]]
    assert flagged.staff_flag
    assert flagged.kind == "no_price"
    assert flagged.quote_id == original
    assert "Hotels!12" not in reply  # internal detail stays private


def test_a_stale_quote_is_forgotten_after_it_is_handled() -> None:
    shared, visitor = Shared(), _visitor()
    _first_quote(shared, visitor)
    later = shared.app(date(2027, 1, 12))
    _visit(later, "Hello again", visitor)
    reply, _ = _visit(later, "Hello again", visitor)
    assert "has passed" not in reply  # not re-checked (or re-flagged) on every visit
    profile = next(iter(shared.visitors.profiles.values()))
    assert profile.last_quote_id is None
    assert profile.trip.get("tour_id") == "T01"  # the trip itself is still remembered
