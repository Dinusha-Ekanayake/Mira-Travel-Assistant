"""Returning visitors (R2): welcome back with the last quote, and remember each turn."""

from __future__ import annotations

from typing import Any

from langchain_core.messages import AnyMessage
from langchain_core.runnables import RunnableConfig

from app.agent.dates import describe_date
from app.agent.deps import GraphDeps
from app.agent.nodes.common import get_trip, say, show, thread_ref
from app.agent.nodes.pricing_node import price_card
from app.agent.quoting import quote_public_tour
from app.agent.state import MiraState
from app.agent.trip import TripDetails, next_missing, trip_fingerprint
from app.booking.store import SavedQuote, enquiry_from_no_price
from app.observability.tracing import get_tracing
from app.pricing.models import NoPrice, NoPriceReason, StaffQuote
from app.ui.catalog import HandoffNotice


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
            # Re-checked like a new quote: a tour withdrawn since is no longer priced.
            fresh = quote_public_tour(deps, saved.quote.request)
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
                lambda: price_card(saved.quote_id, saved.quote, trip.year_inferred),
                config,
            )
            return {
                "messages": messages,
                "last_question": None,
                "priced_fingerprint": trip_fingerprint(trip),
            }
        if isinstance(fresh, StaffQuote):
            fresh_quote = fresh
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
                lambda: price_card(updated.quote_id, fresh_quote, trip.year_inferred),
                config,
            )
            return {
                "messages": messages,
                "last_quote_id": updated.quote_id,
                "last_question": None,
                "priced_fingerprint": trip_fingerprint(trip),
            }
        return await _stale(deps, saved, fresh, trip, owner, config)

    return welcome


async def _stale(
    deps: GraphDeps,
    saved: SavedQuote,
    fresh: NoPrice,
    trip: TripDetails,
    owner: str,
    config: RunnableConfig,
) -> dict[str, Any]:
    """The saved quote can no longer be given. Never show its old price again."""
    if not fresh.staff_flag:
        # Something the traveller can change, usually a trip date that has now passed.
        when = describe_date(saved.quote.request.start_date)
        lead = (
            f"Welcome back. Your last quote was for a trip starting {when}, which has passed."
            if fresh.reason is NoPriceReason.START_DATE_NOT_IN_FUTURE
            else f"Welcome back. {fresh.traveller_view().message}"
        )
        question = "When would you like to travel instead?"
        cleared = trip.model_copy(update={"start_date": None, "date_candidates": ()})
        return {
            "messages": [await say(f"{lead} {question}", config)],
            "trip": cleared.model_dump(mode="json"),
            "last_quote_id": None,
            "last_question": question,
        }
    with get_tracing().span(
        "save_enquiry", kind="tool", input={"reason": fresh.reason.value}
    ) as span:
        enquiry = await deps.store.save_enquiry(
            thread_ref=owner,
            kind="no_price",
            reason=fresh.reason.value,
            staff_flag=True,
            summary={**enquiry_from_no_price(fresh), "revalidating": saved.quote_id},
            trace_id=get_tracing().current_trace_id(),
            quote_id=saved.quote_id,
        )
        span.update(output={"enquiry_id": enquiry.enquiry_id, "staff_flag": True})
    messages: list[AnyMessage] = [
        await say(
            "Welcome back. I can't confirm your last quote at today's rates, so a specialist "
            "will check it and get back to you.",
            config,
        )
    ]
    notice = HandoffNotice(
        id="root",
        title="A specialist will confirm your price",
        body="We've kept your trip details. One of our team will check today's rates.",
        reference=enquiry.enquiry_id,
    )
    messages += await show(f"handoff-{enquiry.enquiry_id.lower()}", notice, config)
    return {
        "messages": messages,
        "last_quote_id": None,
        "last_question": None,
        "priced_fingerprint": trip_fingerprint(trip),
    }


def make_remember(deps: GraphDeps) -> Any:
    """Save what Mira knows after every turn, so a returning visitor isn't asked again.

    Also records which traveller message this turn answered. It is written last, once
    the turn has finished, so a rerun without a new message ends early, while a turn
    that failed part-way can still be retried.
    """

    async def remember(state: MiraState, config: RunnableConfig) -> dict[str, Any]:
        trip = state.get("trip") or {}
        if trip or state.get("last_quote_id"):
            await deps.visitors.save(
                thread_ref(config), trip=trip, last_quote_id=state.get("last_quote_id")
            )
            if trip.get("tour_id"):
                await deps.visitors.record_view(thread_ref(config), str(trip["tour_id"]))
        human_id = (state.get("turn") or {}).get("human_id")
        return {"last_human_id": human_id} if human_id else {}

    return remember
