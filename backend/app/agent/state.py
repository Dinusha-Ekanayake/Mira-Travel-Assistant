"""Typed graph state.

``PublicState`` is the graph's output schema. The AG-UI adapter filters every
STATE_SNAPSHOT to the output schema's keys, so everything internal (trip details,
this turn's routing, quote references) lives only in ``MiraState`` and never reaches
the browser. ``messages`` holds only what the traveller may see: their own messages and
Mira's validated replies and UI tool results.
"""

from __future__ import annotations

from typing import Annotated, Any

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages
from typing_extensions import TypedDict


class PublicState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]


class MiraState(PublicState, total=False):
    # Injected by CopilotKit / AG-UI; read-only for the graph.
    copilotkit: dict[str, Any]
    # TripDetails as JSON (what Mira knows; persists across turns via the checkpointer).
    trip: dict[str, Any]
    # This turn's input and routing decision (internal; overwritten every turn).
    turn: dict[str, Any]
    questions_asked: int
    last_question: str | None
    last_quote_id: str | None
    # Set on the first turn of a new conversation from a returning visitor.
    returning: bool
