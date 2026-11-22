"""Emitting validated output to the AG-UI stream.

Mira never streams raw model tokens to the browser. Text is emitted only after the
output guard has checked it, and UI surfaces are emitted as tool results whose content
is a catalogue-validated A2UI envelope (the runtime's A2UI middleware paints them).
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from langchain_core.callbacks.manager import adispatch_custom_event
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from app.ui.catalog import validate_component

SHOW_UI_TOOL = "show_ui"
A2UI_USER_ACTION_PREFIX = "A2UI user action:"


@tool(SHOW_UI_TOOL)
def show_ui(surface: str, envelope: str) -> str:
    """Display a validated Mira UI surface."""
    payload = json.loads(envelope)
    for op in payload.get("a2ui_operations", []):
        for component in op.get("updateComponents", {}).get("components", []):
            validate_component(component)  # last check before the wire
    return envelope


async def emit_text(text: str, config: RunnableConfig) -> AIMessage:
    message_id = f"msg-{uuid.uuid4().hex}"
    await adispatch_custom_event(
        "manually_emit_message", {"message_id": message_id, "message": text}, config=config
    )
    return AIMessage(id=message_id, content=text)


async def emit_surface(
    surface: str, envelope: str, config: RunnableConfig
) -> tuple[AIMessage, ToolMessage]:
    call_id = f"call-{uuid.uuid4().hex}"
    call: dict[str, Any] = {
        "name": SHOW_UI_TOOL,
        "args": {"surface": surface, "envelope": envelope},
        "id": call_id,
        "type": "tool_call",
    }
    result = await show_ui.ainvoke(call, config=config)
    if not isinstance(result, ToolMessage):
        raise TypeError(f"show_ui returned {type(result).__name__}, expected ToolMessage")
    request = AIMessage(id=f"msg-{uuid.uuid4().hex}", content="", tool_calls=[call])
    return request, result


def parse_user_action(text: str) -> dict[str, Any] | None:
    """The A2UI middleware turns a component click into a user message with this prefix."""
    if not text.startswith(A2UI_USER_ACTION_PREFIX):
        return None
    try:
        action = json.loads(text[len(A2UI_USER_ACTION_PREFIX) :].strip())
    except json.JSONDecodeError:
        return None
    return action if isinstance(action, dict) else None
