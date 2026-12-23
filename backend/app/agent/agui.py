"""The browser-facing AG-UI agent: an allowlist over the adapter's event stream.

The LangGraph adapter can emit RAW events carrying whole node inputs and outputs, and
CUSTOM events echoing internal data. Internal graph state will hold quotes, costs and
margins, so only the event types the browser needs may leave the server, raw copies are
stripped from them, and errors are replaced with a generic message (details stay in
private logs and traces).

Card details typed into the chat are masked in the incoming messages before the run
starts. The graph saves each message as it arrives, so masking inside the graph would
be too late to keep them out of the stored conversation.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from typing import Any

from ag_ui.core import EventType, RunAgentInput, RunErrorEvent
from copilotkit import LangGraphAGUIAgent

from app.agent.guardrails import mask_card_details
from app.agent.runtime import get_visitors
from app.observability.tracing import get_tracing
from app.security.context import current_owner

logger = logging.getLogger("mira.agui")

PUBLIC_EVENT_TYPES = frozenset(
    {
        EventType.RUN_STARTED,
        EventType.RUN_FINISHED,
        EventType.STEP_STARTED,
        EventType.STEP_FINISHED,
        EventType.TEXT_MESSAGE_START,
        EventType.TEXT_MESSAGE_CONTENT,
        EventType.TEXT_MESSAGE_END,
        EventType.TOOL_CALL_START,
        EventType.TOOL_CALL_ARGS,
        EventType.TOOL_CALL_END,
        EventType.TOOL_CALL_RESULT,
        EventType.STATE_SNAPSHOT,
        EventType.MESSAGES_SNAPSHOT,
        EventType.ACTIVITY_SNAPSHOT,
    }
)
PUBLIC_ERROR_MESSAGE = "Something went wrong on our side. Please try again, or ask us to call you."
FOREIGN_THREAD_MESSAGE = "This conversation isn't available here. Please start a new chat."


def mask_run_input(input: RunAgentInput) -> RunAgentInput:
    """Return the run input with card details masked in every traveller message."""
    messages = []
    changed = False
    for message in input.messages:
        if getattr(message, "role", None) == "user":
            content = message.content
            if isinstance(content, str):
                masked, hit = mask_card_details(content)
                if hit:
                    message = message.model_copy(update={"content": masked})
                    changed = True
            elif isinstance(content, list):
                parts = []
                for part in content:
                    text = getattr(part, "text", None)
                    if isinstance(text, str):
                        masked, hit = mask_card_details(text)
                        if hit:
                            part = part.model_copy(update={"text": masked})
                            changed = True
                    parts.append(part)
                message = message.model_copy(update={"content": parts})
        messages.append(message)
    return input.model_copy(update={"messages": messages}) if changed else input


class PublicMiraAgent(LangGraphAGUIAgent):
    """LangGraphAGUIAgent that only emits allowlisted, raw-free events."""

    def __init__(self, **kwargs: Any) -> None:
        kwargs.setdefault("emit_raw_events", False)
        super().__init__(**kwargs)

    async def run(self, input: RunAgentInput) -> AsyncGenerator[Any, None]:
        # A conversation belongs to the browser that started it; another visitor that
        # presents the same thread id gets nothing from it (RETURN-FOREIGN-SESSION).
        input = mask_run_input(input)
        owner = current_owner(input.thread_id)
        if not await get_visitors().claim_thread(input.thread_id, owner):
            logger.warning("refused run on a thread owned by another visitor")
            yield RunErrorEvent(type=EventType.RUN_ERROR, message=FOREIGN_THREAD_MESSAGE)
            return
        # One root trace per traveller turn; graph nodes add child spans to it.
        with get_tracing().turn(input.thread_id) as turn:
            async for event in super().run(input):
                event_type = getattr(event, "type", None)
                if event_type == EventType.RUN_ERROR:
                    logger.error(
                        "agent run failed (trace %s): %s",
                        turn.trace_id,
                        getattr(event, "message", ""),
                    )
                    turn.update(level="ERROR", metadata={"outcome": "run_error"})
                    yield RunErrorEvent(type=EventType.RUN_ERROR, message=PUBLIC_ERROR_MESSAGE)
                    continue
                if event_type not in PUBLIC_EVENT_TYPES:
                    continue
                if getattr(event, "raw_event", None) is not None:
                    event = event.model_copy(update={"raw_event": None})
                yield event
