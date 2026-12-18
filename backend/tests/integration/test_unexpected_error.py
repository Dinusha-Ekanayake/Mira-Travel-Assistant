"""UI-UNEXPECTED-ERROR: a failure inside a graph node during a turn.

The traveller gets the public StatusMessage (tone "error") with a "Try again" button
(the ``retry`` action), the chat stays usable, and a retry never saves a quote or an
enquiry twice, even when the node failed after saving.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

import app.agent.nodes.intake as intake
import app.agent.nodes.planner_node as planner_node
import app.agent.nodes.pricing_node as pricing_node
import app.agent.quoting as quoting
from app.agent.recovery import ERROR_SURFACE
from app.agent.router import Intent
from tests.support.agent_wire import Chat, Wire, components, errors, text
from tests.support.fake_llm import router_output

pytestmark = pytest.mark.dataset

QUICK = "How much is the Sigiriya day tour for 2 adults on 10 January 2027?"
CUSTOM = "Plan us 12 days around Jaffna and the east coast"
FOLLOW_UP = "Tell me about the Sigiriya day tour"
ROUTER = {
    QUICK: router_output(
        Intent.QUOTE, tour_id="T01", adults=2, child_ages=[], date_text="10 January 2027"
    ),
    CUSTOM: router_output(Intent.CUSTOM_TRIP, destinations=["jaffna"], duration_days=12),
    FOLLOW_UP: router_output(Intent.DISCOVER, tour_id="T01"),
}


class Boom(RuntimeError):
    pass


def _fail(*_: Any, **__: Any) -> Any:
    raise Boom("internal detail: Hotels!F12 cost 25000")


def _error_card(events: list[dict[str, Any]]) -> dict[str, Any]:
    assert not errors(events)  # no broken stream: the error is a normal, public card
    status = components(events, "StatusMessage")
    assert len(status) == 1, status
    card = status[0]
    assert card["tone"] == "error"
    assert card["actionLabel"] == "Try again"
    assert card["action"]["event"]["name"] == "retry"
    wire = json.dumps(events)
    assert "Hotels!" not in wire
    assert "Boom" not in wire
    assert ERROR_SURFACE in wire
    return card


def _counts(wire: Wire) -> tuple[int, int]:
    return len(wire.store.quotes), len(wire.store.enquiries)


def test_a_failure_before_any_save_retries_cleanly(monkeypatch: pytest.MonkeyPatch) -> None:
    wire = Wire(router=dict(ROUTER))
    chat = Chat(wire)
    with monkeypatch.context() as m:
        m.setattr(quoting, "price_tour", _fail)
        _error_card(chat.say(QUICK))
    assert _counts(wire) == (0, 0)

    retried = chat.act("retry", {})
    assert not errors(retried)
    prices = components(retried, "PriceBreakdown")
    assert len(prices) == 1
    assert prices[0]["tourId"] == "T01"
    assert len(wire.store.quotes) == 1

    # Clicking the old button again re-runs nothing: the failure is resolved.
    again = chat.act("retry", {})
    assert not errors(again)
    assert not components(again, "StatusMessage")
    assert len(wire.store.quotes) == 1


def test_a_failure_after_saving_a_quote_never_saves_it_twice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wire = Wire(router=dict(ROUTER))
    chat = Chat(wire)
    with monkeypatch.context() as m:
        m.setattr(pricing_node, "_suggestions", _fail)  # fails after save_quote
        card = _error_card(chat.say(QUICK))
    assert "quote was saved" in card["body"]
    saved = _counts(wire)
    assert saved[0] == 1
    quote_id = next(iter(wire.store.quotes))

    retried = chat.act("retry", {})
    assert not errors(retried)
    prices = components(retried, "PriceBreakdown")
    assert [p["quoteId"] for p in prices] == [quote_id]  # the saved quote, shown again
    assert _counts(wire) == saved

    # The last request sent again (a resend without a new message) saves nothing more.
    resend = chat.wire.run(chat.thread, list(chat.history), visitor=chat.visitor)
    assert not errors(resend)
    assert _counts(wire) == saved

    # And the chat carries on normally.
    follow = chat.say(FOLLOW_UP)
    assert not errors(follow)
    assert not components(follow, "StatusMessage")
    assert text(follow)
    assert _counts(wire) == saved


def test_a_failure_after_saving_an_enquiry_never_saves_it_twice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wire = Wire(router=dict(ROUTER))
    chat = Chat(wire)
    with monkeypatch.context() as m:
        m.setattr(planner_node, "HandoffNotice", _fail)  # fails after save_enquiry
        _error_card(chat.say(CUSTOM))
    assert _counts(wire) == (0, 1)

    retried = chat.act("retry", {})
    assert not errors(retried)
    assert not components(retried, "StatusMessage")
    assert _counts(wire) == (0, 1)


def test_a_router_failure_shows_the_card_and_a_retry_re_runs_the_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wire = Wire(router=dict(ROUTER))
    chat = Chat(wire)
    with monkeypatch.context() as m:
        m.setattr(intake, "build_router_prompt", _fail)
        _error_card(chat.say(QUICK))
    assert _counts(wire) == (0, 0)

    retried = chat.act("retry", {})
    assert not errors(retried)
    assert len(components(retried, "PriceBreakdown")) == 1
    assert wire.llm.calls[-1] == ("router", QUICK)  # the original request, re-run
    assert len(wire.store.quotes) == 1


def test_retry_with_nothing_failed_is_harmless() -> None:
    wire = Wire(router=dict(ROUTER))
    chat = Chat(wire)
    events = chat.act("retry", {})
    assert not errors(events)
    assert not components(events, "StatusMessage")
    assert _counts(wire) == (0, 0)
