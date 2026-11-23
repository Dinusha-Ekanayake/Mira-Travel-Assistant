"""Mira's traveller workflow (plan section 3).

input_guard -> router -> one of: discovery | pricing | answer | planner | simple | welcome
            -> remember -> END

Conditional edges mean each turn runs only the nodes it needs. Pricing, permissions and
UI validation are code; the model only routes, extracts and writes grounded answers.
"""

from __future__ import annotations

from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.agent.deps import GraphDeps
from app.agent.nodes.answer import make_answer
from app.agent.nodes.booking import make_booking
from app.agent.nodes.common import get_trip
from app.agent.nodes.discovery import make_discovery
from app.agent.nodes.intake import make_input_guard, make_router
from app.agent.nodes.memory import make_remember, make_welcome
from app.agent.nodes.planner_node import make_planner
from app.agent.nodes.pricing_node import make_pricing
from app.agent.nodes.simple import make_simple
from app.agent.state import MiraState, PublicState
from app.agent.trip import next_missing

ACTION_NODES = ("discovery", "pricing", "answer", "planner", "simple", "welcome", "booking")
_WELCOME_INTENTS = {"greeting", "unclear", "discover"}


def route_after_router(state: MiraState) -> str:
    turn = state.get("turn") or {}
    intent = turn.get("intent")
    trip = get_trip(state)
    if intent == "book":
        return "booking"
    if turn.get("too_long") or intent == "off_topic":
        return "simple"
    if intent == "info":
        return "answer"
    if intent == "custom_trip":
        return "planner"
    if turn.get("requested_experience") and trip.tour_id is None:
        return "planner"  # asked for something we do not sell (S16)
    if state.get("returning") and intent in _WELCOME_INTENTS:
        return "welcome"  # returning visitor: greet with what Mira already knows (R2)
    if intent == "greeting":
        return "discovery"
    return "pricing" if next_missing(trip) is None else "discovery"


def build_graph(
    deps: GraphDeps, checkpointer: BaseCheckpointSaver[Any] | None = None
) -> CompiledStateGraph[Any, Any, Any, Any]:
    builder = StateGraph(MiraState, input_schema=MiraState, output_schema=PublicState)
    builder.add_node("input_guard", make_input_guard(deps))
    builder.add_node("router", make_router(deps))
    builder.add_node("discovery", make_discovery(deps))
    builder.add_node("pricing", make_pricing(deps))
    builder.add_node("answer", make_answer(deps))
    builder.add_node("planner", make_planner(deps))
    builder.add_node("simple", make_simple())
    builder.add_node("welcome", make_welcome(deps))
    builder.add_node("booking", make_booking(deps))
    builder.add_node("remember", make_remember(deps))

    builder.add_edge(START, "input_guard")
    builder.add_edge("input_guard", "router")
    builder.add_conditional_edges("router", route_after_router, list(ACTION_NODES))
    for node in ACTION_NODES:
        builder.add_edge(node, "remember")
    builder.add_edge("remember", END)
    return builder.compile(checkpointer=checkpointer)
