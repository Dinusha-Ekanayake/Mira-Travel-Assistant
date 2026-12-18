"""Graph-level checks that need the internal state, which the browser never sees.

These run the compiled graph directly (same nodes and deps as ``/agent``) with an
in-memory checkpointer, then read the checkpointed state.
"""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableLambda
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_graph
from app.agent.nodes.common import last_user_text, message_text
from app.agent.router import Intent
from app.api.main import build_deps
from app.booking.store import InMemoryQuoteStore
from app.content.catalogue import load_catalogue
from app.visitors.store import InMemoryVisitorStore
from tests.support.agent_wire import settings
from tests.support.fake_llm import FakeLLM, router_output

pytestmark = pytest.mark.dataset

WEEK = "We want to see the ancient cities, about a week."
QUICK = "How much is the Sigiriya and Minneriya day tour for 2 adults on 10 January 2027?"


def _graph(dataset_root: Path, scripts: dict[str, Any]) -> tuple[Any, FakeLLM, InMemoryQuoteStore]:
    llm = FakeLLM(scripts)
    store = InMemoryQuoteStore()
    deps = build_deps(
        settings(),
        load_catalogue(dataset_root / "content"),
        llm=llm,
        store=store,
        visitors=InMemoryVisitorStore(),
    )
    return build_graph(deps, checkpointer=MemorySaver()), llm, store


def _turn(graph: Any, thread: str, message: HumanMessage) -> dict[str, Any]:
    config: dict[str, Any] = {"configurable": {"thread_id": thread}}

    async def go() -> dict[str, Any]:
        await graph.ainvoke({"messages": [message]}, config=config)
        return dict((await graph.aget_state(config)).values)

    return asyncio.run(go())


def test_a_firm_choice_sets_the_trip_type_from_the_tour(dataset_root: Path) -> None:
    graph, _, _ = _graph(
        dataset_root,
        {"router": lambda _t: router_output(Intent.DISCOVER, duration_days=7)},
    )
    state = _turn(graph, f"t-{uuid.uuid4().hex}", HumanMessage(id="u1", content=WEEK))
    assert state["trip"]["tour_id"] == "T09"
    assert state["trip"]["trip_type"] == "multi_day"


def test_multimodal_content_is_read_as_its_text_parts(dataset_root: Path) -> None:
    out = router_output(
        Intent.QUOTE, tour_id="T01", adults=2, child_ages=[], date_text="10 January 2027"
    )
    graph, llm, store = _graph(dataset_root, {"router": lambda _t: out})
    message = HumanMessage(
        id="u1",
        content=[
            {"type": "text", "text": QUICK},
            {"type": "image_url", "image_url": {"url": "https://example.invalid/x.png"}},
        ],
    )
    state = _turn(graph, f"t-{uuid.uuid4().hex}", message)
    assert llm.calls[0][1] == QUICK  # no "[{'type': ...}]" repr reached the model
    assert len(store.quotes) == 1
    assert state["last_human_id"] == "u1"


def test_message_text_joins_text_parts_only() -> None:
    message = HumanMessage(content=["Hello", {"type": "text", "text": "there"}, {"type": "x"}])
    assert message_text(message) == "Hello there"
    assert last_user_text({"messages": [message]}) == "Hello there"
    assert last_user_text({"messages": []}) == ""


def test_pricing_without_a_complete_trip_asks_instead_of_failing(dataset_root: Path) -> None:
    """Routing never sends an incomplete trip to pricing, but if it did: ask, don't crash."""
    from app.agent.nodes.pricing_node import make_pricing

    deps = build_deps(
        settings(),
        load_catalogue(dataset_root / "content"),
        llm=FakeLLM({}),
        store=InMemoryQuoteStore(),
        visitors=InMemoryVisitorStore(),
    )
    pricing = make_pricing(deps)
    config: dict[str, Any] = {"configurable": {"thread_id": "t-direct"}}
    state: dict[str, Any] = {"trip": {"tour_id": "T01"}, "turn": {}, "messages": []}
    update = asyncio.run(RunnableLambda(pricing).ainvoke(state, config))
    assert update["messages"]
    assert "last_quote_id" not in update
