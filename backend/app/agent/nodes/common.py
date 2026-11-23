"""Helpers shared by the graph nodes: replies, surfaces, state access."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from pydantic import BaseModel

from app.agent.events import emit_surface, emit_text
from app.agent.output_guard import check_reply
from app.agent.state import MiraState
from app.agent.trip import TripDetails
from app.observability.tracing import get_tracing
from app.security.context import current_owner
from app.ui.catalog import surface_json

DECLINE_RULE_CHANGE = (
    "I can't change our prices or offer discounts, but I can prepare a normal quote."
)


def last_user_text(state: MiraState) -> str:
    for message in reversed(state.get("messages", [])):
        if isinstance(message, HumanMessage):
            return str(message.content)
    return ""


def get_trip(state: MiraState) -> TripDetails:
    raw = state.get("trip")
    return TripDetails.model_validate(raw) if raw else TripDetails()


def thread_ref(config: RunnableConfig) -> str:
    """Owner reference for saved quotes: the visitor's, else derived from the thread.

    Always a one-way hash; never the raw visitor or thread id.
    """
    thread = str((config.get("configurable") or {}).get("thread_id", "anonymous"))
    return current_owner(thread)


async def say(text: str, config: RunnableConfig, *, cited_texts: Sequence[str] = ()) -> AIMessage:
    """Emit text after the output guard; blocked text is replaced and traced."""
    result = check_reply(text, cited_texts=cited_texts)
    if not result.ok:
        with get_tracing().span("output_guard", kind="guardrail") as span:
            span.update(output={"blocked": list(result.reasons)}, level="WARNING")
    return await emit_text(result.safe_text, config)


async def show(surface_id: str, component: BaseModel, config: RunnableConfig) -> list[AnyMessage]:
    """Validate one component and emit it as its own A2UI surface."""
    with get_tracing().span(
        "ui_validator", kind="guardrail", input={"component": type(component).__name__}
    ) as span:
        envelope = surface_json(surface_id, [component])
        span.update(output={"valid": True, "surface": surface_id})
    request, result = await emit_surface(surface_id, envelope, config)
    return [request, result]


def opening(turn: dict[str, Any]) -> str:
    return f"{DECLINE_RULE_CHANGE} " if turn.get("rule_change") else ""


def tool_results(messages: list[AnyMessage]) -> list[ToolMessage]:
    return [m for m in messages if isinstance(m, ToolMessage)]
