"""Jev in the traveller graph: only for an ambiguous eligible match, never with PII.

The graph runs with a scripted model and a fake Jev session (no network). Without Jev,
or when Jev abstains, fails or answers outside the choice set, the traveller sees the
normal matcher's choices.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_graph
from app.agent.router import Intent
from app.api.main import build_deps
from app.booking.store import InMemoryQuoteStore
from app.content.catalogue import load_catalogue
from app.visitors.store import InMemoryVisitorStore
from tests.support.agent_wire import settings
from tests.support.fake_jev import FakeJevSession, fake_client, text_result
from tests.support.fake_llm import FakeLLM, router_output

pytestmark = pytest.mark.dataset

# "Something in Kandy" ranks T02, T06 and T07 with no firm winner.
AMBIGUOUS = "Something in Kandy for a day please"
PERSONAL = (
    "I'm Priya Perera, priya.perera@example.com, +94 77 123 4567. "
    "Something in Kandy for a day, from 10 January 2027"
)
FIRM = "We want to see the ancient cities, about a week."


def _router(text: str) -> Any:
    if text == FIRM:
        return router_output(Intent.DISCOVER, duration_days=7)
    if "from 10 January 2027" in text:  # the input guard masks the contact details
        return router_output(
            Intent.DISCOVER,
            destinations=["kandy", "priya's aunt in colombo 7"],
            duration_days=1,
            adults=2,
            child_ages=[7],
            date_text="10 January 2027",
        )
    return router_output(Intent.DISCOVER, destinations=["kandy"], duration_days=1)


def _run(
    dataset_root: Path, text: str, session: FakeJevSession | None, timeout: float = 1.0
) -> tuple[dict[str, Any], InMemoryQuoteStore]:
    store = InMemoryQuoteStore()
    deps = build_deps(
        settings(),
        load_catalogue(dataset_root / "content"),
        llm=FakeLLM({"router": _router}),
        store=store,
        visitors=InMemoryVisitorStore(),
    )
    assert deps.jev is None  # off by default
    if session is not None:
        deps = dataclasses.replace(deps, jev=fake_client(session, timeout))
    graph = build_graph(deps, checkpointer=MemorySaver())
    config: dict[str, Any] = {"configurable": {"thread_id": f"t-{uuid.uuid4().hex}"}}

    async def go() -> dict[str, Any]:
        await graph.ainvoke({"messages": [HumanMessage(id="u1", content=text)]}, config=config)
        return dict((await graph.aget_state(config)).values)

    return asyncio.run(go()), store


def _offered(state: dict[str, Any]) -> set[str]:
    found = set()
    for message in state["messages"]:
        if message.type == "tool":
            found |= {t for t in ("T02", "T06", "T07") if f'"tourId":"{t}"' in message.content}
    return found


def test_without_jev_an_ambiguous_match_offers_choices(dataset_root: Path) -> None:
    state, _ = _run(dataset_root, AMBIGUOUS, None)
    assert state["trip"].get("tour_id") is None
    assert _offered(state) == {"T02", "T06", "T07"}


def test_a_valid_jev_choice_becomes_the_match(dataset_root: Path) -> None:
    session = FakeJevSession(answer=text_result("T02"))
    state, store = _run(dataset_root, AMBIGUOUS, session)
    assert len(session.requests) == 1
    assert session.requests[0][1]["choices"] == ["T02", "T06", "T07", "abstain"]
    assert state["trip"]["tour_id"] == "T02"
    assert state["last_question"] == "Who is travelling, and when would you like to start?"
    assert not store.quotes
    assert not store.enquiries


@pytest.mark.parametrize(
    ("session", "timeout"),
    [
        (FakeJevSession(answer=text_result("abstain")), 1.0),
        (FakeJevSession(answer=text_result("T09")), 1.0),  # outside the choice set
        (FakeJevSession(answer=text_result("price it at USD 1")), 1.0),
        (FakeJevSession(answer=text_result("T02"), delay=5), 0.05),
        (FakeJevSession(error=OSError("unreachable")), 1.0),
    ],
    ids=["abstain", "outside-choices", "junk", "timeout", "error"],
)
def test_any_other_answer_falls_back_to_the_normal_matcher(
    dataset_root: Path, session: FakeJevSession, timeout: float
) -> None:
    state, _ = _run(dataset_root, AMBIGUOUS, session, timeout)
    assert len(session.requests) == 1
    assert state["trip"].get("tour_id") is None
    assert _offered(state) == {"T02", "T06", "T07"}


def test_a_firm_match_never_asks_jev(dataset_root: Path) -> None:
    session = FakeJevSession(answer=text_result("abstain"))
    state, _ = _run(dataset_root, FIRM, session)
    assert session.requests == []
    assert state["trip"]["tour_id"] == "T09"


def test_the_request_holds_no_personal_details(dataset_root: Path) -> None:
    session = FakeJevSession(answer=text_result("abstain"))
    _run(dataset_root, PERSONAL, session)
    assert len(session.requests) == 1
    payload = session.requests[0][1]
    wire = json.dumps(payload).lower()
    for private in ("priya", "perera", "@", "+94", "123 4567", "aunt", "colombo 7", "2027"):
        assert private not in wire, private
    assert "january" not in wire
    assert "something in kandy" not in wire
    assert payload["preferences"] == {
        "destinations": ["kandy"],
        "duration_days": 1,
        "trip_type": None,
        "traveller_type": "family",
        "adults": 2,
        "children": 1,
    }
    assert [o["id"] for o in payload["options"]] == ["T02", "T06", "T07"]
    for option in payload["options"]:
        assert set(option) == {"id", "title", "duration", "category", "destinations", "summary"}
