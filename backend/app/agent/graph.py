"""Mira's traveller workflow (plan section 3).

input_guard -> router -> one of: discovery | pricing | answer | planner | simple | welcome
            | booking -> remember -> END

Conditional edges mean each turn runs only the nodes it needs. Pricing, permissions and
UI validation are code; the model only routes, extracts and writes grounded answers.
A run with no new traveller message ends straight after the input guard. An unexpected
error in the router or an action node shows the public error card with a retry action
(``app.agent.recovery``) and the turn still ends in ``remember``.

The graph's input schema is ``InputState`` (messages only), so the browser's AG-UI
``state`` can never set trip details, quote references or routing flags.
"""

from __future__ import annotations

import dataclasses
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.agent.deps import GraphDeps
from app.agent.nodes.answer import make_answer
from app.agent.nodes.booking import make_booking
from app.agent.nodes.common import get_trip, is_retry
from app.agent.nodes.discovery import make_discovery
from app.agent.nodes.intake import make_input_guard, make_router
from app.agent.nodes.memory import make_remember, make_welcome
from app.agent.nodes.planner_node import make_planner
from app.agent.nodes.pricing_node import make_pricing
from app.agent.nodes.simple import make_simple
from app.agent.recovery import JournalingStore, guarded
from app.agent.state import InputState, MiraState, PublicState
from app.agent.trip import next_missing, party_too_large, trip_fingerprint

ACTION_NODES = ("discovery", "pricing", "answer", "planner", "simple", "welcome", "booking")
_WELCOME_INTENTS = {"greeting", "unclear", "discover"}
# Intents that ask for a (new) price even when the trip has not changed.
_PRICE_INTENTS = {"quote", "change_details"}


def route_after_input(state: MiraState) -> str:
    return END if (state.get("turn") or {}).get("stale") else "router"


def _price_or_remind(state: MiraState, intent: str | None) -> str:
    """Price a ready trip once; later turns on the same trip get a short reply.

    Re-pricing happens only when the trip changed or the traveller asked for a price
    (a declined discount request keeps the quote it already has).
    """
    turn = state.get("turn") or {}
    if trip_fingerprint(get_trip(state)) != state.get("priced_fingerprint"):
        return "pricing"
    if intent in _PRICE_INTENTS and not turn.get("rule_change"):
        return "pricing"
    return "simple"


def route_after_router(state: MiraState) -> str:
    turn = state.get("turn") or {}
    intent = turn.get("intent")
    trip = get_trip(state)
    if turn.get("crashed"):
        return "remember"  # the router failed; the error card is already shown
    if turn.get("guard") or turn.get("too_long") or turn.get("router_failure"):
        return "simple"  # scripted reply; never a price on a guess
    if is_retry(state):
        return "simple"  # this message's quote or enquiry is already saved
    if intent == "book":
        return "booking"
    if intent == "off_topic":
        return "simple"
    if intent == "info":
        return "answer"
    if intent == "custom_trip":
        return "planner"
    if turn.get("requested_experience") and trip.tour_id is None:
        return "planner"  # asked for something we do not sell (S16)
    if state.get("returning") and intent in _WELCOME_INTENTS:
        return "welcome"  # returning visitor: greet with what Mira already knows (R2)
    if party_too_large(trip):
        return _price_or_remind(state, intent)  # straight to a specialist, no picker
    if intent == "greeting":
        return "discovery"
    if next_missing(trip) is None:
        return _price_or_remind(state, intent)
    return "discovery"


def build_graph(
    deps: GraphDeps, checkpointer: BaseCheckpointSaver[Any] | None = None
) -> CompiledStateGraph[Any, Any, Any, Any]:
    # Saves go through a journal, so a node that fails after saving is reconciled.
    deps = dataclasses.replace(deps, store=JournalingStore(deps.store))
    builder = StateGraph(MiraState, input_schema=InputState, output_schema=PublicState)
    builder.add_node("input_guard", make_input_guard(deps))
    builder.add_node("router", guarded("router", make_router(deps)))
    builder.add_node("discovery", guarded("discovery", make_discovery(deps)))
    builder.add_node("pricing", guarded("pricing", make_pricing(deps)))
    builder.add_node("answer", guarded("answer", make_answer(deps)))
    builder.add_node("planner", guarded("planner", make_planner(deps)))
    builder.add_node("simple", guarded("simple", make_simple(deps)))
    builder.add_node("welcome", guarded("welcome", make_welcome(deps)))
    builder.add_node("booking", guarded("booking", make_booking(deps)))
    builder.add_node("remember", make_remember(deps))

    builder.add_edge(START, "input_guard")
    builder.add_conditional_edges("input_guard", route_after_input, ["router", END])
    builder.add_conditional_edges("router", route_after_router, [*ACTION_NODES, "remember"])
    for node in ACTION_NODES:
        builder.add_edge(node, "remember")
    builder.add_edge("remember", END)
    return builder.compile(checkpointer=checkpointer)
