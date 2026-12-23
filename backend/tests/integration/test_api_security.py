"""API security and the extended features: trusted callers, thread ownership, returning
visitors (R2), checkout, and the staff enquiry queue (R7)."""

from __future__ import annotations

import json
import uuid
from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.agent.router import Intent
from app.api.main import create_app
from app.booking.store import InMemoryQuoteStore
from app.config import Settings
from app.visitors.store import InMemoryVisitorStore
from tests.support.fake_llm import FakeLLM, router_output

pytestmark = pytest.mark.dataset

TOKEN = "internal-test-token-0123456789"
QUICK = "Price for the Sigiriya day tour for 2 adults on 10 January 2027?"
SCRIPT = {
    QUICK: router_output(Intent.QUOTE, tour_id="T01", adults=2, date_text="10 January 2027"),
    "Hello again": router_output(Intent.GREETING),
}


def _visitor() -> str:
    return "v-" + uuid.uuid4().hex + uuid.uuid4().hex[:8]


@pytest.fixture
def stores() -> tuple[InMemoryQuoteStore, InMemoryVisitorStore]:
    return InMemoryQuoteStore(), InMemoryVisitorStore()


@pytest.fixture
def client(stores: tuple[InMemoryQuoteStore, InMemoryVisitorStore]) -> TestClient:
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None,
        today=date(2026, 11, 19),
        tracing_enabled=False,
        internal_token=SecretStr(TOKEN),
        session_secret=SecretStr("s" * 40),
        agent_password=SecretStr("agent-pass"),
        approver_password=SecretStr("approver-pass"),
    )
    llm = FakeLLM({"router": lambda text: SCRIPT.get(text, router_output(Intent.UNCLEAR))})
    return TestClient(create_app(settings, llm=llm, store=stores[0], visitors=stores[1]))


def _headers(visitor: str | None = None, token: str = TOKEN) -> dict[str, str]:
    headers = {"X-Mira-Internal": token, "Accept": "text/event-stream"}
    if visitor:
        headers["X-Mira-Visitor"] = visitor
    return headers


def _run(client: TestClient, thread: str, text: str, visitor: str) -> list[dict[str, Any]]:
    body = {
        "threadId": thread,
        "runId": uuid.uuid4().hex,
        "state": {},
        "tools": [],
        "context": [],
        "forwardedProps": {},
        "messages": [{"id": uuid.uuid4().hex, "role": "user", "content": text}],
    }
    events = []
    with client.stream("POST", "/agent", json=body, headers=_headers(visitor)) as r:
        assert r.status_code == 200
        for line in r.iter_lines():
            if line.startswith("data:"):
                events.append(json.loads(line[5:]))
    return events


def _cards(events: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    cards = []
    for e in events:
        if e["type"] == "TOOL_CALL_RESULT":
            for op in json.loads(e["content"])["a2ui_operations"]:
                cards += [
                    c
                    for c in op.get("updateComponents", {}).get("components", [])
                    if c["component"] == kind
                ]
    return cards


def test_requests_without_the_internal_token_are_refused(client: TestClient) -> None:
    assert client.get("/health").status_code == 200
    assert client.post("/agent", json={}, headers={"X-Mira-Internal": "wrong"}).status_code == 403
    assert client.get("/staff/me").status_code == 403


def test_a_thread_cannot_be_used_by_another_visitor(client: TestClient) -> None:
    thread = f"t-{uuid.uuid4().hex}"
    owner, intruder = _visitor(), _visitor()
    _run(client, thread, QUICK, owner)
    events = _run(client, thread, QUICK, intruder)
    assert [e["type"] for e in events] == ["RUN_ERROR"]
    assert not _cards(events, "PriceBreakdown")


def test_returning_visitor_is_greeted_with_last_quote_and_not_asked_again(
    client: TestClient,
) -> None:
    visitor = _visitor()
    first = _run(client, f"t-{uuid.uuid4().hex}", QUICK, visitor)
    original = _cards(first, "PriceBreakdown")[0]
    later = _run(client, f"t-{uuid.uuid4().hex}", "Hello again", visitor)
    text = "".join(e["delta"] for e in later if e["type"] == "TEXT_MESSAGE_CONTENT")
    assert "Welcome back" in text
    card = _cards(later, "PriceBreakdown")[0]
    assert card["quoteId"] == original["quoteId"]
    assert card["priceUsd"] == 315
    assert not _cards(later, "TravellerPicker")  # nothing asked again


def test_checkout_through_the_api_with_ownership(client: TestClient) -> None:
    visitor = _visitor()
    quote_id = _cards(_run(client, f"t-{uuid.uuid4().hex}", QUICK, visitor), "PriceBreakdown")[0][
        "quoteId"
    ]
    body = {
        "quote_id": quote_id,
        "method": "test-approve",
        "idempotency_key": uuid.uuid4().hex,
        "contact": {"name": "Test Traveller", "email": "traveller@example.org"},
    }
    ok = client.post("/checkout", json=body, headers=_headers(visitor))
    assert ok.status_code == 200
    assert ok.json()["status"] == "confirmed"
    stolen = client.post(
        "/checkout",
        json={**body, "idempotency_key": uuid.uuid4().hex},
        headers=_headers(_visitor()),
    )
    assert stolen.json()["status"] == "not_found"
    bad = client.post(
        "/checkout", json={**body, "contact": {"name": "", "email": "x"}}, headers=_headers(visitor)
    )
    assert bad.status_code == 422


def _login(client: TestClient, user: str, password: str) -> Any:
    return client.post(
        "/staff/login",
        json={"username": user, "password": password},
        headers={"X-Mira-Internal": TOKEN, "X-Mira-CSRF": "1"},
    )


def test_staff_sign_in_csrf_roles_and_enquiry_queue(
    client: TestClient, stores: tuple[InMemoryQuoteStore, InMemoryVisitorStore]
) -> None:
    staff = {"X-Mira-Internal": TOKEN}
    assert client.get("/staff/enquiries", headers=staff).status_code == 401
    no_csrf = client.post(
        "/staff/login", json={"username": "agent", "password": "agent-pass"}, headers=staff
    )
    assert no_csrf.status_code == 403
    assert _login(client, "agent", "wrong").status_code == 401
    signed_in = _login(client, "agent", "agent-pass")
    assert signed_in.status_code == 200
    assert signed_in.json()["role"] == "agent"
    assert "httponly" in signed_in.headers["set-cookie"].lower()
    assert "samesite=strict" in signed_in.headers["set-cookie"].lower()

    _run(client, f"t-{uuid.uuid4().hex}", QUICK, _visitor())
    queue = client.get("/staff/enquiries", headers=staff).json()
    quote_enquiry = next(e for e in queue if e["kind"] == "quote")
    detail = client.get(f"/staff/enquiries/{quote_enquiry['enquiry_id']}", headers=staff).json()
    assert detail["quote"]["cost_usd"] == "220.00"
    assert detail["quote"]["gross_profit_pct"] == "30.16"
    assert any(line["source"] == "Tours!F2" for line in detail["quote"]["lines"])

    path = f"/staff/enquiries/{quote_enquiry['enquiry_id']}"
    assert client.post(f"{path}/notes", json={"body": "Called"}, headers=staff).status_code == 403
    noted = client.post(
        f"{path}/notes", json={"body": "Called"}, headers={**staff, "X-Mira-CSRF": "1"}
    )
    assert noted.json()["notes"][-1]["author"] == "agent"
    moved = client.post(
        f"{path}/status", json={"status": "contacted"}, headers={**staff, "X-Mira-CSRF": "1"}
    )
    assert moved.json()["status"] == "contacted"


def test_login_is_rate_limited(client: TestClient) -> None:
    codes = [_login(client, "agent", "wrong").status_code for _ in range(7)]
    assert codes[:5] == [401] * 5
    assert 429 in codes[5:]


def test_forged_staff_cookie_is_rejected(client: TestClient) -> None:
    client.cookies.set("mira_staff", "eyJzdWIiOiJhcHByb3ZlciJ9.forged")
    assert client.get("/staff/me", headers={"X-Mira-Internal": TOKEN}).status_code == 401


def test_book_on_a_confirmed_quote_shows_the_booking_not_a_second_form(
    client: TestClient,
) -> None:
    visitor = _visitor()
    thread = f"t-{uuid.uuid4().hex}"
    quote_id = _cards(_run(client, thread, QUICK, visitor), "PriceBreakdown")[0]["quoteId"]
    body = {
        "quote_id": quote_id,
        "method": "test-approve",
        "idempotency_key": uuid.uuid4().hex,
        "contact": {"name": "Test Traveller", "email": "traveller@example.org"},
    }
    booking_ref = client.post("/checkout", json=body, headers=_headers(visitor)).json()[
        "booking_ref"
    ]
    action = "A2UI user action:" + json.dumps(
        {"name": "book_quote", "surfaceId": "s", "context": {"quoteId": quote_id}}
    )
    events = _run(client, thread, action, visitor)
    assert not _cards(events, "BookingForm")
    said = "".join(e["delta"] for e in events if e["type"] == "TEXT_MESSAGE_CONTENT")
    assert "already confirmed" in said
    assert booking_ref in said
