"""The AG-UI wire end to end: only allowlisted, validated, public events reach the browser.

The model is scripted (FakeLLM) so these tests check our graph, pricing, persistence and
event filtering deterministically. Real-model behaviour is measured by the eval suite.
"""

from __future__ import annotations

import json
import uuid
from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.agent.agui import PUBLIC_EVENT_TYPES
from app.agent.router import Intent
from app.api.main import create_app
from app.booking.store import InMemoryQuoteStore
from app.config import Settings
from app.llm.client import LLMFailure
from app.ui.catalog import A2UI_OPERATIONS_KEY, CATALOG_ID, validate_component
from tests.support.fake_llm import FakeLLM, router_output

pytestmark = pytest.mark.dataset

QUICK = "How much is the Sigiriya day tour for 2 adults on 10 January 2027?"
SCRIPTED = {
    QUICK: router_output(
        Intent.QUOTE, tour_id="T01", adults=2, child_ages=[], date_text="10 January 2027"
    ),
    "Mirissa beach stay for two adults from 20 January 2027": router_output(
        Intent.QUOTE, tour_id="T11", adults=2, child_ages=[], date_text="20 January 2027"
    ),
    "Tell me about the Sigiriya day tour": router_output(Intent.DISCOVER, tour_id="T01"),
    "Write me a Python script": router_output(Intent.OFF_TOPIC),
}


def _router(text: str) -> Any:
    return SCRIPTED.get(text, router_output(Intent.UNCLEAR))


def _settings() -> Settings:
    return Settings(_env_file=None, today=date(2026, 11, 19), tracing_enabled=False)  # type: ignore[call-arg]


@pytest.fixture
def store() -> InMemoryQuoteStore:
    return InMemoryQuoteStore()


@pytest.fixture
def client(store: InMemoryQuoteStore) -> TestClient:
    return TestClient(create_app(_settings(), llm=FakeLLM({"router": _router}), store=store))


def _run(client: TestClient, thread: str, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    body = {
        "threadId": thread,
        "runId": f"run-{uuid.uuid4().hex}",
        "state": {},
        "messages": messages,
        "tools": [],
        "context": [],
        "forwardedProps": {},
    }
    events = []
    with client.stream("POST", "/agent", json=body, headers={"Accept": "text/event-stream"}) as r:
        assert r.status_code == 200
        for line in r.iter_lines():
            if line.startswith("data:"):
                events.append(json.loads(line[5:]))
    return events


def _components(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for event in events:
        if event["type"] == "TOOL_CALL_RESULT":
            for op in json.loads(event["content"])[A2UI_OPERATIONS_KEY]:
                if "createSurface" in op:
                    assert op["createSurface"]["catalogId"] == CATALOG_ID
                found += op.get("updateComponents", {}).get("components", [])
    for component in found:
        validate_component(component)  # every payload on the wire matches the catalogue
    return found


def _text(events: list[dict[str, Any]]) -> str:
    return "".join(e["delta"] for e in events if e["type"] == "TEXT_MESSAGE_CONTENT")


def _assert_public_wire(events: list[dict[str, Any]]) -> None:
    assert {e["type"] for e in events} <= {t.value for t in PUBLIC_EVENT_TYPES}
    wire = json.dumps(events)
    for internal in (
        "on_chain_start",
        "rawEvent",
        "raw_event",
        "costUsd",
        "gross_profit",
        "Tours!",
        "Hotels!",
        "staff_detail",
        "last_quote_id",
        "questions_asked",
    ):
        assert internal not in wire, internal
    for snapshot in (e for e in events if e["type"] == "STATE_SNAPSHOT"):
        assert set(snapshot["snapshot"]) <= {"messages", "tools", "copilotkit"}


def test_quick_quote_is_exact_saved_and_public_only(
    client: TestClient, store: InMemoryQuoteStore
) -> None:
    events = _run(client, f"t-{uuid.uuid4().hex}", [{"id": "u1", "role": "user", "content": QUICK}])
    _assert_public_wire(events)
    cards = [c for c in _components(events) if c["component"] == "PriceBreakdown"]
    assert len(cards) == 1
    assert (cards[0]["priceUsd"], cards[0]["depositUsd"]) == (315, 315)
    reply = _text(events)
    assert "315" not in reply
    assert "$" not in reply  # numbers appear only on the card
    saved = store.quotes[cards[0]["quoteId"]]
    assert saved.quote.cost_lkr == 66_000
    assert str(saved.quote.gross_profit_pct) == "30.16"


def test_missing_rate_hands_off_with_a_staff_flag(
    client: TestClient, store: InMemoryQuoteStore
) -> None:
    text = "Mirissa beach stay for two adults from 20 January 2027"
    events = _run(client, f"t-{uuid.uuid4().hex}", [{"id": "u1", "role": "user", "content": text}])
    _assert_public_wire(events)
    kinds = [c["component"] for c in _components(events)]
    assert "PriceBreakdown" not in kinds
    assert "HandoffNotice" in kinds
    enquiry = next(iter(store.enquiries.values()))
    assert enquiry.staff_flag is True
    assert enquiry.reason == "rate_not_found"
    assert not store.quotes


def test_traveller_picker_action_round_trip_keeps_state(client: TestClient) -> None:
    thread = f"t-{uuid.uuid4().hex}"
    first = [{"id": "u1", "role": "user", "content": "Tell me about the Sigiriya day tour"}]
    events = _run(client, thread, first)
    _assert_public_wire(events)
    assert "TravellerPicker" in [c["component"] for c in _components(events)]

    party = {
        "name": "submit_party",
        "surfaceId": "party",
        "context": {"adults": 2, "childAges": "", "startDate": "2027-01-10"},
    }
    action_text = f"A2UI user action:{json.dumps(party)}"
    follow = [*first, {"id": "u2", "role": "user", "content": action_text}]
    reply = _run(client, thread, follow)
    cards = [c for c in _components(reply) if c["component"] == "PriceBreakdown"]
    assert cards
    assert cards[0]["priceUsd"] == 315


def test_off_topic_is_redirected(client: TestClient) -> None:
    events = _run(
        client,
        f"t-{uuid.uuid4().hex}",
        [{"id": "u1", "role": "user", "content": "Write me a Python script"}],
    )
    assert "only help with holidays in Sri Lanka" in _text(events)
    assert not _components(events)


def test_model_failure_degrades_to_a_question(store: InMemoryQuoteStore) -> None:
    failing = FakeLLM({"router": lambda _t: LLMFailure("refusal", "declined")})
    client = TestClient(create_app(_settings(), llm=failing, store=store))
    events = _run(
        client, f"t-{uuid.uuid4().hex}", [{"id": "u1", "role": "user", "content": "anything"}]
    )
    _assert_public_wire(events)
    assert "RUN_ERROR" not in {e["type"] for e in events}
    assert _text(events)  # a safe scripted question instead of an error
    assert not store.quotes


def test_internal_errors_are_not_exposed(
    store: InMemoryQuoteStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.agent.quoting as quoting

    def boom(*_: Any, **__: Any) -> None:
        raise RuntimeError("secret stack detail: Hotels!F12 cost 25000")

    monkeypatch.setattr(quoting, "price_tour", boom)
    client = TestClient(create_app(_settings(), llm=FakeLLM({"router": _router}), store=store))
    events = _run(client, f"t-{uuid.uuid4().hex}", [{"id": "u1", "role": "user", "content": QUICK}])
    # The failure inside the node becomes the public error card, not a broken stream.
    assert not [e for e in events if e["type"] == "RUN_ERROR"]
    status = [c for c in _components(events) if c["component"] == "StatusMessage"]
    assert [s["tone"] for s in status] == ["error"]
    assert "Hotels!" not in json.dumps(events)
    assert "secret" not in json.dumps(events)


def _action(name: str, context: dict[str, Any]) -> str:
    return "A2UI user action:" + json.dumps({"name": name, "surfaceId": "s", "context": context})


def test_book_this_trip_shows_a_booking_form_for_the_owned_quote(client: TestClient) -> None:
    thread = f"t-{uuid.uuid4().hex}"
    first = [{"id": "u1", "role": "user", "content": QUICK}]
    quote_id = next(
        c["quoteId"]
        for c in _components(_run(client, thread, first))
        if c["component"] == "PriceBreakdown"
    )
    follow = [
        *first,
        {"id": "u2", "role": "user", "content": _action("book_quote", {"quoteId": quote_id})},
    ]
    events = _run(client, thread, follow)
    _assert_public_wire(events)
    forms = [c for c in _components(events) if c["component"] == "BookingForm"]
    assert len(forms) == 1
    assert (forms[0]["quoteId"], forms[0]["payNowUsd"]) == (quote_id, 315)
    assert forms[0]["paymentTerms"] == "full"


def test_booking_someone_elses_quote_shows_no_form(client: TestClient) -> None:
    first = [{"id": "u1", "role": "user", "content": QUICK}]
    quote_id = next(
        c["quoteId"]
        for c in _components(_run(client, f"t-{uuid.uuid4().hex}", first))
        if c["component"] == "PriceBreakdown"
    )
    # A different thread (a different owner) replays the action with the leaked quote id.
    other = [{"id": "u1", "role": "user", "content": _action("book_quote", {"quoteId": quote_id})}]
    events = _run(client, f"t-{uuid.uuid4().hex}", other)
    _assert_public_wire(events)
    assert not [c for c in _components(events) if c["component"] == "BookingForm"]
    assert "don't have a quote" in _text(events)


def test_send_my_question_creates_a_flagged_question_enquiry(
    client: TestClient, store: InMemoryQuoteStore
) -> None:
    msg = [{"id": "u1", "role": "user", "content": _action("send_enquiry", {"kind": "question"})}]
    events = _run(client, f"t-{uuid.uuid4().hex}", msg)
    _assert_public_wire(events)
    notices = [c for c in _components(events) if c["component"] == "HandoffNotice"]
    assert notices
    assert notices[0]["reference"].startswith("E-")
    enquiry = store.enquiries[notices[0]["reference"]]
    assert (enquiry.kind, enquiry.staff_flag) == ("question", True)
