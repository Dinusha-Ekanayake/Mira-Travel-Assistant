"""Returning visitors (R2): welcome back with the last quote, and remember each turn."""

from __future__ import annotations

from typing import Any

from langchain_core.messages import AnyMessage
from langchain_core.runnables import RunnableConfig

from app.agent.deps import GraphDeps
from app.agent.nodes.common import get_trip, say, show, thread_ref
from app.agent.nodes.pricing_node import price_card
from app.agent.state import MiraState
from app.agent.trip import next_missing
from app.observability.tracing import get_tracing
from app.pricing.engine import price_tour
from app.pricing.models import StaffQuote


def make_welcome(deps: GraphDeps) -> Any:
    """Greet a returning visitor with their last quote, checked against today's rates."""

    async def welcome(state: MiraState, config: RunnableConfig) -> dict[str, Any]:
        owner = thread_ref(config)
        trip = get_trip(state)
        messages: list[AnyMessage] = []
        saved = None
        if state.get("last_quote_id"):
            saved = await deps.store.get_quote(str(state["last_quote_id"]), thread_ref=owner)
        if saved is None:
            missing = next_missing(trip)
            known = deps.catalogue.public_document(trip.tour_id) if trip.tour_id else None
            lead = (
                f"Welcome back. Last time you were looking at {known.title}."
                if known
                else "Welcome back."
            )
            follow = (
                " Shall I prepare a price?"
                if missing is None
                else " Tell me if anything has changed, and I'll carry on from there."
            )
            messages.append(await say(lead + follow, config))
            return {"messages": messages, "last_question": None}

        with get_tracing().span(
            "revalidate_quote", kind="tool", input={"quote_id": saved.quote_id}
        ) as span:
            fresh = price_tour(
                deps.rate_book,
                saved.quote.request,
                today=deps.clock.today(),
                settings=deps.pricing_settings,
            )
            unchanged = isinstance(fresh, StaffQuote) and (fresh.price_usd, fresh.deposit_usd) == (
                saved.quote.price_usd,
                saved.quote.deposit_usd,
            )
            span.update(output={"unchanged": unchanged})

        if unchanged:
            messages.append(
                await say(
                    "Welcome back. Here is the quote I prepared for you last time. "
                    "I've checked it against today's rates and it still stands.",
                    config,
                )
            )
            messages += await show(
                f"quote-{saved.quote_id.lower()}",
                price_card(saved.quote_id, saved.quote, trip.year_inferred),
                config,
            )
            return {"messages": messages, "last_question": None}
        if isinstance(fresh, StaffQuote):
            updated = await deps.store.save_quote(
                thread_ref=owner, quote=fresh, trace_id=get_tracing().current_trace_id()
            )
            messages.append(
                await say(
                    "Welcome back. Our rates have changed since your last quote, so here is an "
                    "updated one for the same trip.",
                    config,
                )
            )
            messages += await show(
                f"quote-{updated.quote_id.lower()}",
                price_card(updated.quote_id, fresh, trip.year_inferred),
                config,
            )
            return {"messages": messages, "last_quote_id": updated.quote_id, "last_question": None}
        messages.append(
            await say(
                "Welcome back. I can't confirm your last quote at today's rates, so a specialist "
                "will check it and get back to you.",
                config,
            )
        )
        return {"messages": messages, "last_question": None}

    return welcome


def make_remember(deps: GraphDeps) -> Any:
    """Save what Mira knows after every turn, so a returning visitor isn't asked again."""

    async def remember(state: MiraState, config: RunnableConfig) -> dict[str, Any]:
        trip = state.get("trip") or {}
        if trip or state.get("last_quote_id"):
            await deps.visitors.save(
                thread_ref(config), trip=trip, last_quote_id=state.get("last_quote_id")
            )
            if trip.get("tour_id"):
                await deps.visitors.record_view(thread_ref(config), str(trip["tour_id"]))
        return {}

    return remember
