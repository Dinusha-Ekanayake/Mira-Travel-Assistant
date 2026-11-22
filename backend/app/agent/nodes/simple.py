"""Short scripted replies: off-topic, over-long input, booking (until checkout exists)."""

from __future__ import annotations

from typing import Any

from langchain_core.runnables import RunnableConfig

from app.agent.nodes.common import say
from app.agent.state import MiraState

OFF_TOPIC = (
    "I can only help with holidays in Sri Lanka with Ceylon Compass. "
    "Would you like help finding a tour?"
)
TOO_LONG = "That message is a bit long for me. Could you tell me the key points in a few lines?"
BOOKING_SOON = (
    "Thanks. Online booking isn't open yet, so one of our team will contact you to confirm "
    "this quote."
)


def make_simple() -> Any:
    async def simple(state: MiraState, config: RunnableConfig) -> dict[str, Any]:
        turn = state.get("turn") or {}
        if turn.get("too_long"):
            text = TOO_LONG
        elif turn.get("intent") == "book":
            text = BOOKING_SOON
        else:
            text = OFF_TOPIC
        return {"messages": [await say(text, config)], "last_question": None}

    return simple
