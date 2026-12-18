"""pricing + enquiry: deterministic quote, saved for staff, shown as a price card (R5, R6).

The model is not involved. Text around the card comes from templates and contains no
amounts; the numbers on the card come from the stored quote. Only published tours are
priced (``quote_public_tour``), and a party over the P01 cap goes to a specialist
before anything else is asked.
"""

from __future__ import annotations

from typing import Any

from langchain_core.messages import AnyMessage
from langchain_core.runnables import RunnableConfig
from pydantic import ValidationError

from app.agent.dates import describe_date
from app.agent.deps import GraphDeps
from app.agent.nodes.common import get_trip, opening, saved_for, say, show, thread_ref
from app.agent.nodes.discovery import make_discovery, tour_card
from app.agent.quoting import quote_public_tour
from app.agent.recommend import explain, suggest_related
from app.agent.state import MiraState
from app.agent.trip import TripDetails, party_too_large, trip_fingerprint
from app.booking.store import enquiry_from_no_price, enquiry_from_quote
from app.observability.tracing import get_tracing
from app.pricing.models import (
    SPECIALIST_MESSAGE,
    TRAVELLER_MESSAGES,
    NoPrice,
    NoPriceReason,
    Party,
    QuoteRequest,
    StaffQuote,
)
from app.ui.catalog import Action, EventAction, HandoffNotice, PriceBreakdown

MAX_TRAVELLERS_LABEL = 80  # PriceBreakdown.travellers


def _plural(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


def travellers_label(party: Party) -> str:
    """'2 adults, 2 children (aged 7, 10), 1 infant'; compressed when it would not fit.

    A long list of ages becomes a range ("18 children aged 4-11") so the label always
    fits the price card.
    """
    children = sorted(a for a in party.child_ages if a >= 2)
    infants = [a for a in party.child_ages if a < 2]
    parts = [_plural(party.adults, "adult", "adults")]
    if children:
        ages = ", ".join(str(a) for a in children)
        parts.append(f"{_plural(len(children), 'child', 'children')} (aged {ages})")
    if infants:
        parts.append(_plural(len(infants), "infant", "infants"))
    label = ", ".join(parts)
    if len(label) <= MAX_TRAVELLERS_LABEL or not children:
        return label[:MAX_TRAVELLERS_LABEL]
    parts[1] = (
        f"{_plural(len(children), 'child', 'children')} aged {children[0]}-{children[-1]}"
        if children[0] != children[-1]
        else f"{_plural(len(children), 'child', 'children')} aged {children[0]}"
    )
    return ", ".join(parts)[:MAX_TRAVELLERS_LABEL]


def price_card(quote_id: str, quote: StaffQuote, year_inferred: bool) -> PriceBreakdown:
    public = quote.traveller_view()
    return PriceBreakdown(
        id="root",
        quote_id=quote_id,
        tour_id=public.tour_id,
        tour_name=public.tour_name,
        start_date=public.start_date.isoformat(),
        end_date=public.end_date.isoformat(),
        travellers=travellers_label(quote.request.party),
        price_usd=int(public.price_usd),
        deposit_usd=int(public.deposit_usd),
        balance_usd=int(public.balance_usd),
        balance_due_date=public.balance_due_date.isoformat() if public.balance_due_date else None,
        payment_terms=public.payment_terms,
        year_inferred=year_inferred,
        action=Action(event=EventAction(name="book_quote", context={"quoteId": quote_id})),
    )


def make_pricing(deps: GraphDeps) -> Any:
    ask_instead = make_discovery(deps)

    async def pricing(state: MiraState, config: RunnableConfig) -> dict[str, Any]:
        trip = get_trip(state)
        turn = state.get("turn") or {}
        owner = thread_ref(config)
        fingerprint = trip_fingerprint(trip)
        if party_too_large(trip):
            reply = TRAVELLER_MESSAGES[NoPriceReason.GROUP_TOO_LARGE]
            update = await trip_handoff(
                deps, trip, NoPriceReason.GROUP_TOO_LARGE, reply, turn, owner, config
            )
            return {**update, "priced_fingerprint": fingerprint}
        if trip.tour_id is None or trip.adults is None or trip.start_date is None:
            # Routing sends only complete trips here; if one is not, ask, don't fail.
            return dict(await ask_instead(state, config))
        try:
            request = QuoteRequest(
                tour_id=trip.tour_id,
                start_date=trip.start_date,
                party=Party(adults=trip.adults, child_ages=trip.child_ages or ()),
            )
        except ValidationError:
            update = await trip_handoff(
                deps, trip, NoPriceReason.TOUR_NOT_RATED, SPECIALIST_MESSAGE, turn, owner, config
            )
            return {**update, "priced_fingerprint": fingerprint}
        tracing = get_tracing()
        with tracing.span(
            "pricing",
            kind="tool",
            input={
                "tour_id": request.tour_id,
                "start_date": request.start_date.isoformat(),
                "adults": trip.adults,
                "child_ages": list(trip.child_ages or ()),
            },
        ) as span:
            result = quote_public_tour(deps, request)
            if isinstance(result, StaffQuote):
                span.update(
                    output={
                        "price_usd": str(result.price_usd),
                        "deposit_usd": str(result.deposit_usd),
                        "cost_usd": str(result.cost_usd),
                        "gross_profit_pct": str(result.gross_profit_pct),
                        "lines": [
                            {
                                "code": li.code,
                                "amount": str(li.amount),
                                "currency": li.currency.value,
                                "source": li.source,
                            }
                            for li in result.line_items
                        ],
                    }
                )
            else:
                span.update(output={"no_price": result.reason.value, "detail": result.staff_detail})

        messages: list[AnyMessage] = []
        trace_id = tracing.current_trace_id()
        if isinstance(result, StaffQuote):
            quote = result
            with tracing.span("save_quote", kind="tool") as span:
                saved = await deps.store.save_quote(
                    thread_ref=owner, quote=result, trace_id=trace_id
                )
                span.update(output={"quote_id": saved.quote_id})
            when = describe_date(request.start_date)
            reply = (
                f"{opening(turn)}Here is your quote for {result.tour_name}, starting {when}, "
                f"for {travellers_label(request.party)}. It comes from our current rates."
            )
            conflict = deps.catalogue.duration_conflict(request.tour_id, deps.rate_book)
            if conflict is not None:
                # The page and the costing row disagree on the tour's length (T06). The price
                # follows the workbook; a specialist confirms the itinerary before any booking.
                await deps.store.save_enquiry(
                    thread_ref=owner,
                    kind="booking_help",
                    reason="duration_conflict",
                    staff_flag=True,
                    summary={**enquiry_from_quote(result), "detail": conflict.staff_message},
                    trace_id=trace_id,
                    quote_id=saved.quote_id,
                )
                reply += (
                    " Our tour page and our rates describe this tour's length differently, "
                    "so one of our travel specialists will confirm the itinerary with you "
                    "before you book."
                )
            messages.append(await say(reply, config, tone="quote"))
            messages += await show(
                f"quote-{saved.quote_id.lower()}",
                lambda: price_card(saved.quote_id, quote, trip.year_inferred),
                config,
            )
            messages += await _suggestions(deps, request.tour_id, trip.destinations, owner, config)
            return {
                "messages": messages,
                "last_quote_id": saved.quote_id,
                "last_question": None,
                "priced_fingerprint": fingerprint,
                **saved_for(turn),
            }
        update = await _no_price(deps, result, turn, owner, trace_id, config)
        if result.staff_flag:
            update["priced_fingerprint"] = fingerprint  # handed off: don't hand off again
        return update

    return pricing


async def _suggestions(
    deps: GraphDeps,
    tour_id: str,
    preferred: tuple[str, ...] | list[str] | None,
    owner: str,
    config: RunnableConfig,
) -> list[AnyMessage]:
    """Related tours after a quote. Browsing history is read only with consent."""
    profile = await deps.visitors.load(owner)
    browsing = profile.browsing if profile is not None and profile.consent_browsing else None
    with get_tracing().span(
        "recommend", kind="tool", input={"consent": browsing is not None}
    ) as span:
        found = suggest_related(
            deps.catalogue,
            tour_id,
            preferred_destinations=tuple(preferred or ()),
            browsing=browsing,
        )
        span.update(output={"tour_ids": [s.tour_id for s in found]})
    if not found:
        return []
    messages: list[AnyMessage] = [await say(explain(found), config)]
    for i, suggestion in enumerate(found):
        doc = deps.catalogue.public_document(suggestion.tour_id)
        if doc is not None:
            messages += await show(f"related-{doc.doc_id.lower()}", tour_card(doc, i + 1), config)
    return messages


def _handoff_notice(reference: str) -> HandoffNotice:
    return HandoffNotice(
        id="root",
        title="A specialist will confirm your price",
        body=(
            "We've saved your trip details. "
            "One of our team will check the rates and get back to you."
        ),
        reference=reference,
    )


async def _no_price(
    deps: GraphDeps,
    result: NoPrice,
    turn: dict[str, Any],
    owner: str,
    trace_id: str | None,
    config: RunnableConfig,
) -> dict[str, Any]:
    public = result.traveller_view()
    messages: list[AnyMessage] = []
    if not result.staff_flag:
        # Something the traveller can fix (past date, no adult): ask, don't escalate.
        messages.append(await say(f"{opening(turn)}{public.message}", config))
        return {"messages": messages, "last_question": public.message}
    with get_tracing().span(
        "save_enquiry", kind="tool", input={"reason": result.reason.value}
    ) as span:
        enquiry = await deps.store.save_enquiry(
            thread_ref=owner,
            kind="no_price",
            reason=result.reason.value,
            staff_flag=True,
            summary=enquiry_from_no_price(result),
            trace_id=trace_id,
        )
        span.update(output={"enquiry_id": enquiry.enquiry_id, "staff_flag": True})
    messages.append(await say(f"{opening(turn)}{public.message}", config))
    reference = enquiry.enquiry_id
    messages += await show(f"handoff-{reference.lower()}", _handoff_notice(reference), config)
    # An earlier quote was for a different trip; it no longer stands for this one.
    return {"messages": messages, "last_question": None, "last_quote_id": None, **saved_for(turn)}


async def trip_handoff(
    deps: GraphDeps,
    trip: TripDetails,
    reason: NoPriceReason,
    reply: str,
    turn: dict[str, Any],
    owner: str,
    config: RunnableConfig,
) -> dict[str, Any]:
    """Hand a trip that cannot be priced as asked (for example 25 people) to a specialist.

    Used before a full quote request exists, so the enquiry summary is the trip itself.
    """
    tracing = get_tracing()
    with tracing.span("save_enquiry", kind="tool", input={"reason": reason.value}) as span:
        enquiry = await deps.store.save_enquiry(
            thread_ref=owner,
            kind="no_price",
            reason=reason.value,
            staff_flag=True,
            summary={
                "trip": trip.model_dump(mode="json", exclude_defaults=True),
                "reason": reason.value,
            },
            trace_id=tracing.current_trace_id(),
        )
        span.update(output={"enquiry_id": enquiry.enquiry_id, "staff_flag": True})
    messages: list[AnyMessage] = [await say(f"{opening(turn)}{reply}", config)]
    reference = enquiry.enquiry_id
    messages += await show(f"handoff-{reference.lower()}", _handoff_notice(reference), config)
    # An earlier quote was for a different trip; it no longer stands for this one.
    return {"messages": messages, "last_question": None, "last_quote_id": None, **saved_for(turn)}
