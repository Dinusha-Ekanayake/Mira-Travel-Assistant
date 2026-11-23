"""Consent-aware personalization (bonus): CONSENT-OFF, CONSENT-ON, CONSENT-WITHDRAW.

Without consent, suggestions after a quote come only from tours that share places with
it. With consent, tours this browser looked at also count, and the reply says so.
Withdrawal deletes the history and suggestions go back to shared places alone.
"""

from __future__ import annotations

import uuid
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.agent.recommend import explain, suggest_related
from app.agent.router import Intent
from app.api.main import create_app
from app.config import Settings
from app.content.catalogue import Catalogue, load_catalogue
from app.visitors.store import InMemoryVisitorStore
from tests.integration.test_api_security import TOKEN, _cards, _headers, _run, _visitor
from tests.support.fake_llm import FakeLLM, router_output

pytestmark = pytest.mark.dataset

SIGIRIYA = "Price the Sigiriya day tour for 2 adults on 10 January 2027"
WHALES = "Price whale watching in Mirissa for 2 adults on 15 January 2027"
SCRIPT = {
    SIGIRIYA: router_output(Intent.QUOTE, tour_id="T01", adults=2, date_text="10 January 2027"),
    WHALES: router_output(Intent.QUOTE, tour_id="T05", adults=2, date_text="15 January 2027"),
}
SHARED = "Related tours that visit some of the same places:"
PERSONAL = "Based on tours you've looked at here"


@pytest.fixture
def catalogue(dataset_root: Path) -> Catalogue:
    return load_catalogue(dataset_root / "content")


@pytest.fixture
def visitors() -> InMemoryVisitorStore:
    return InMemoryVisitorStore()


@pytest.fixture
def client(visitors: InMemoryVisitorStore) -> TestClient:
    settings = Settings(
        _env_file=None,
        today=date(2026, 11, 19),
        tracing_enabled=False,
        internal_token=SecretStr(TOKEN),
        session_secret=SecretStr("s" * 40),
    )
    llm = FakeLLM({"router": lambda text: SCRIPT.get(text, router_output(Intent.UNCLEAR))})
    return TestClient(create_app(settings, llm=llm, visitors=visitors))


def _quote(client: TestClient, text: str, visitor: str) -> tuple[str, list[str]]:
    events = _run(client, f"t-{uuid.uuid4().hex}", text, visitor)
    reply = "".join(e["delta"] for e in events if e["type"] == "TEXT_MESSAGE_CONTENT")
    return reply, [c["tourId"] for c in _cards(events, "TourCard")]


def _consent(client: TestClient, visitor: str, value: bool) -> Any:
    return client.post("/visitor/consent", json={"consent": value}, headers=_headers(visitor))


def test_ranking_uses_browsing_only_when_given(catalogue: Catalogue) -> None:
    off = suggest_related(catalogue, "T01")
    assert [s.tour_id for s in off] == ["T08", "T09"]  # most places shared with T01
    assert {s.basis for s in off} == {"shared_destinations"}
    on = suggest_related(catalogue, "T01", browsing=("T05",))
    assert [s.tour_id for s in on] == ["T08", "T10"]  # T10 also visits Mirissa
    assert on[1].basis == "your_browsing"
    assert explain(on).startswith(PERSONAL)
    assert explain(off) == SHARED
    assert all(s.tour_id not in {"T14", "T15"} for s in suggest_related(catalogue, "T12"))


def test_volunteered_places_count_without_consent(catalogue: Catalogue) -> None:
    plain = suggest_related(catalogue, "T05", limit=3)
    assert [s.tour_id for s in plain] == ["T10", "T11"]  # only these share Mirissa
    ranked = suggest_related(catalogue, "T05", preferred_destinations=("galle",), limit=3)
    assert [s.tour_id for s in ranked] == ["T10", "T11", "T04"]  # Galle, as the traveller said
    assert {s.basis for s in ranked} == {"shared_destinations"}


def test_consent_off_uses_tour_links_and_records_nothing(
    client: TestClient, visitors: InMemoryVisitorStore
) -> None:
    # CONSENT-OFF
    visitor = _visitor()
    assert client.get("/visitor/consent", headers=_headers(visitor)).json() == {"consent": False}
    _quote(client, WHALES, visitor)
    reply, cards = _quote(client, SIGIRIYA, visitor)
    assert SHARED in reply
    assert cards == ["T08", "T09"]
    assert all(p.browsing == () for p in visitors.profiles.values())


def test_consent_on_adds_browsing_and_says_so(
    client: TestClient, visitors: InMemoryVisitorStore
) -> None:
    # CONSENT-ON
    visitor = _visitor()
    assert _consent(client, visitor, True).json() == {"consent": True}
    assert client.get("/visitor/consent", headers=_headers(visitor)).json() == {"consent": True}
    _quote(client, WHALES, visitor)
    reply, cards = _quote(client, SIGIRIYA, visitor)
    assert PERSONAL in reply
    assert cards == ["T08", "T10"]
    assert "$" not in reply  # suggestions carry no prices


def test_withdrawal_deletes_history_and_returns_to_tour_links(
    client: TestClient, visitors: InMemoryVisitorStore
) -> None:
    # CONSENT-WITHDRAW
    visitor = _visitor()
    _consent(client, visitor, True)
    _quote(client, WHALES, visitor)
    assert any(p.browsing for p in visitors.profiles.values())
    assert _consent(client, visitor, False).json() == {"consent": False}
    assert all(p.browsing == () for p in visitors.profiles.values())
    reply, cards = _quote(client, SIGIRIYA, visitor)
    assert SHARED in reply
    assert cards == ["T08", "T09"]
    assert all(p.browsing == () for p in visitors.profiles.values())  # collection stopped
