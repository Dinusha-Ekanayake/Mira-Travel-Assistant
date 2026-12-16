"""Short scripted replies, with no model call and no saved records.

Used for off-topic and over-long messages, input-guard hits (prompt injection, a typed
card number), a router that failed, and turns on a trip that is already priced: a
"thanks" or an unclear reply must not save another quote or staff enquiry.
"""

from __future__ import annotations

from typing import Any

from langchain_core.messages import AnyMessage
from langchain_core.runnables import RunnableConfig

from app.agent.deps import GraphDeps
from app.agent.guardrails import CARD_NOTICE, INJECTION_REFUSAL
from app.agent.nodes.common import get_trip, opening, say, show, thread_ref
from app.agent.nodes.discovery import DATE_HELP
from app.agent.nodes.pricing_node import price_card
from app.agent.state import MiraState

OFF_TOPIC = (
    "I can only help with holidays in Sri Lanka with Ceylon Compass. "
    "Would you like help finding a tour?"
)
TOO_LONG = "That message is a bit long for me. Could you tell me the key points in a few lines?"
NOT_CAUGHT = "Sorry, I didn't catch that."
SAY_AGAIN = "Could you say it another way?"
QUOTE_STANDS = (
    "Your quote above still stands. You can book it from the card, or tell me what "
    "you'd like to change."
)
HANDED_OFF = (
    "Our team has your trip details and will be in touch. Is there anything else I can help with?"
)


def make_simple(deps: GraphDeps) -> Any:
    async def simple(state: MiraState, config: RunnableConfig) -> dict[str, Any]:
        turn = state.get("turn") or {}
        if turn.get("guard") == "card":
            return {"messages": [await say(CARD_NOTICE, config)], "last_question": None}
        if turn.get("guard") == "injection":
            return {"messages": [await say(INJECTION_REFUSAL, config)], "last_question": None}
        if turn.get("too_long"):
            return {"messages": [await say(TOO_LONG, config)], "last_question": None}
        if turn.get("intent") == "off_topic":
            return {"messages": [await say(OFF_TOPIC, config)], "last_question": None}
        if turn.get("router_failure"):
            # Ask again rather than act on a guess; the last question still stands.
            follow = state.get("last_question") or SAY_AGAIN
            return {"messages": [await say(f"{NOT_CAUGHT} {follow}", config)]}
        if turn.get("date_unparsed"):
            return {"messages": [await say(f"{opening(turn)}{DATE_HELP}", config)]}
        return await _already_priced(deps, state, turn, config)

    return simple


async def _already_priced(
    deps: GraphDeps, state: MiraState, turn: dict[str, Any], config: RunnableConfig
) -> dict[str, Any]:
    """The trip has not changed since it was priced or handed off: say so, save nothing.

    A declined price change ("can you do it for 250?") shows the same stored quote
    again, so the traveller sees the price is unchanged; so does a retried turn whose
    quote was saved before the run failed.
    """
    messages: list[AnyMessage] = []
    quote_id = state.get("last_quote_id")
    saved = (
        await deps.store.get_quote(str(quote_id), thread_ref=thread_ref(config))
        if quote_id
        else None
    )
    if saved is None:
        messages.append(await say(f"{opening(turn)}{HANDED_OFF}", config))
        return {"messages": messages, "last_question": None}
    messages.append(await say(f"{opening(turn)}{QUOTE_STANDS}", config, tone="quote"))
    retried = bool(turn.get("human_id")) and turn.get("human_id") == state.get("effects_human_id")
    if turn.get("rule_change") or retried:
        year_inferred = get_trip(state).year_inferred
        messages += await show(
            f"quote-{saved.quote_id.lower()}",
            lambda: price_card(saved.quote_id, saved.quote, year_inferred),
            config,
        )
    return {"messages": messages, "last_question": None}
