"""Short scripted replies: off-topic and over-long input."""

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


def make_simple() -> Any:
    async def simple(state: MiraState, config: RunnableConfig) -> dict[str, Any]:
        turn = state.get("turn") or {}
        text = TOO_LONG if turn.get("too_long") else OFF_TOPIC
        return {"messages": [await say(text, config)], "last_question": None}

    return simple
