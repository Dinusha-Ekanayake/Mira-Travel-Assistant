"""Helpers shared by the graph nodes: replies, surfaces, state access."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from typing import Any

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from pydantic import BaseModel, ValidationError

from app.agent.events import emit_surface, emit_text
from app.agent.output_guard import Tone, check_reply
from app.agent.state import MiraState
from app.agent.trip import TripDetails
from app.observability.tracing import get_tracing
from app.security.context import current_owner
from app.ui.catalog import StatusMessage, UIValidationError, surface_json

logger = logging.getLogger("mira.agent")

DECLINE_RULE_CHANGE = (
    "I can't change our prices or offer discounts, but I can prepare a normal quote."
)
CARD_UNAVAILABLE = StatusMessage(
    id="root",
    tone="info",
    title="Details not shown",
    body="I couldn't show this card here. Tell me what you'd like to change and I'll carry on.",
)


def message_text(message: AnyMessage) -> str:
    """Plain text of a message; multimodal content keeps only its text parts."""
    content = message.content
    if isinstance(content, str):
        return content
    parts: list[str] = []
    for part in content:
        if isinstance(part, str):
            parts.append(part)
        elif isinstance(part, dict) and part.get("type") == "text":
            parts.append(str(part.get("text", "")))
    return " ".join(p for p in parts if p)


def last_human(state: MiraState) -> HumanMessage | None:
    for message in reversed(state.get("messages", [])):
        if isinstance(message, HumanMessage):
            return message
    return None


def last_user_text(state: MiraState) -> str:
    message = last_human(state)
    return message_text(message) if message is not None else ""


def get_trip(state: MiraState) -> TripDetails:
    raw = state.get("trip")
    return TripDetails.model_validate(raw) if raw else TripDetails()


def thread_ref(config: RunnableConfig) -> str:
    """Owner reference for saved quotes: the visitor's, else derived from the thread.

    Always a one-way hash; never the raw visitor or thread id.
    """
    thread = str((config.get("configurable") or {}).get("thread_id", "anonymous"))
    return current_owner(thread)


async def say(
    text: str,
    config: RunnableConfig,
    *,
    cited_texts: Sequence[str] = (),
    tone: Tone | None = None,
) -> AIMessage:
    """Emit text after the output guard; blocked text is replaced and traced."""
    result = check_reply(text, cited_texts=cited_texts, tone=tone)
    if not result.ok:
        with get_tracing().span("output_guard", kind="guardrail") as span:
            span.update(output={"blocked": list(result.reasons)}, level="WARNING")
    return await emit_text(result.safe_text, config)


ComponentSource = BaseModel | Callable[[], BaseModel]


async def show(
    surface_id: str, component: ComponentSource, config: RunnableConfig
) -> list[AnyMessage]:
    """Validate one component and emit it as its own A2UI surface.

    ``component`` may be a factory, so a card whose data does not fit the catalogue
    (for example a party the picker cannot hold) becomes a neutral status card instead
    of failing the whole turn.
    """
    with get_tracing().span(
        "ui_validator", kind="guardrail", input={"surface": surface_id}
    ) as span:
        try:
            built = component if isinstance(component, BaseModel) else component()
            envelope = surface_json(surface_id, [built])
            span.update(output={"valid": True, "component": type(built).__name__})
        except (ValidationError, UIValidationError) as exc:
            logger.warning("card for %s failed validation: %s", surface_id, type(exc).__name__)
            span.update(output={"valid": False}, level="WARNING")
            envelope = surface_json(surface_id, [CARD_UNAVAILABLE])
    request, result = await emit_surface(surface_id, envelope, config)
    return [request, result]


def is_retry(state: MiraState) -> bool:
    """A turn re-run for a message whose quote or enquiry was already saved.

    Either the same message again (the run failed after the save), or the ``retry``
    action for a turn that failed after saving (``retry_of`` names that message).
    """
    effects = state.get("effects_human_id")
    turn = state.get("turn") or {}
    return bool(effects) and effects in (turn.get("human_id"), turn.get("retry_of"))


def saved_for(turn: dict[str, Any]) -> dict[str, Any]:
    """State marking that this turn's message already led to a saved quote or enquiry."""
    human_id = turn.get("human_id")
    return {"effects_human_id": human_id} if human_id else {}


def opening(turn: dict[str, Any]) -> str:
    """What goes before a node's own reply: a declined rule change, then any notice."""
    lead = f"{DECLINE_RULE_CHANGE} " if turn.get("rule_change") else ""
    notice = turn.get("notice")
    return f"{lead}{notice} " if notice else lead


def tool_results(messages: list[AnyMessage]) -> list[ToolMessage]:
    return [m for m in messages if isinstance(m, ToolMessage)]
