"""Typed graph state.

``PublicState`` is the graph's output schema and ``InputState`` its input schema. The
AG-UI adapter filters every STATE_SNAPSHOT to the output keys and every run's input to
the input keys, and LangGraph itself only writes input-schema channels from a run's
input. So the browser can send messages (and CopilotKit's own key) but can never set
trip details, quote references or routing flags: those live only in ``MiraState`` and
are written by the graph's nodes. ``messages`` holds only what the traveller may see:
their own messages and Mira's validated replies and UI tool results.
"""

from __future__ import annotations

from typing import Annotated, Any

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages
from typing_extensions import TypedDict


class PublicState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]


class InputState(PublicState, total=False):
    # Injected by CopilotKit / AG-UI; read-only for the graph and never trusted.
    copilotkit: dict[str, Any]


class MiraState(InputState, total=False):
    # TripDetails as JSON (what Mira knows; persists across turns via the checkpointer).
    trip: dict[str, Any]
    # This turn's input and routing decision (internal; overwritten every turn).
    turn: dict[str, Any]
    questions_asked: int
    last_question: str | None
    last_quote_id: str | None
    # Set on the first turn of a new conversation from a returning visitor.
    returning: bool
    # Fingerprint (tour, party, dates) of the trip last priced or handed off, so a
    # "thanks" on a complete trip does not save another quote or enquiry.
    priced_fingerprint: str | None
    # Id of the last traveller message the graph acted on: a rerun without a new
    # message must not repeat its side effects.
    last_human_id: str | None
    # Id of the traveller message whose quote or enquiry was saved. A retried turn
    # (same message, the run failed after the save) re-shows instead of saving again.
    effects_human_id: str | None
    # The input of a turn that failed with an unexpected error, for the "retry" action
    # (cleared by the next turn that finishes).
    failed_turn: dict[str, Any] | None
