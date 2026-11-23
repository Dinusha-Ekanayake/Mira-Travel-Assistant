"""pricing + enquiry: deterministic quote, saved for staff, shown as a price card (R5, R6).

The model is not involved. Text around the card comes from templates and contains no
amounts; the numbers on the card come from the stored quote.
"""

from __future__ import annotations

from typing import Any

from langchain_core.messages import AnyMessage
from langchain_core.runnables import RunnableConfig

from app.agent.dates import describe_date
from app.agent.deps import GraphDeps
from app.agent.nodes.common import get_trip, opening, say, show, thread_ref
from app.agent.nodes.discovery import tour_card
from app.agent.recommend import explain, suggest_related
from app.agent.state import MiraState
from app.booking.store import enquiry_from_no_price
from app.observability.tracing import get_tracing
from app.pricing.engine import price_tour
from app.pricing.models import NoPrice, Party, QuoteRequest, StaffQuote
from app.ui.catalog import Action, EventAction, HandoffNotice, PriceBreakdown


def travellers_label(party: Party) -> str:
    parts = [f"{party.adults} adult{'s' if party.adults != 1 else ''}"]
    children = [a for a in party.child_ages if a >= 2]
    infants = [a for a in party.child_ages if a < 2]
    if children:
        ages = ", ".join(str(a) for a in children)
        parts.append(f"{len(children)} child{'ren' if len(children) != 1 else ''} (aged {ages})")
    if infants:
        parts.append(f"{len(infants)} infant{'s' if len(infants) != 1 else ''}")
    return ", ".join(parts)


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
    async def pricing(state: MiraState, config: RunnableConfig) -> dict[str, Any]:
        trip = get_trip(state)
        turn = state.get("turn") or {}
        if trip.tour_id is None or trip.adults is None or trip.start_date is None:
            raise ValueError("pricing reached without a complete trip")  # routing bug
        request = QuoteRequest(
            tour_id=trip.tour_id,
            start_date=trip.start_date,
            party=Party(adults=trip.adults, child_ages=trip.child_ages or ()),
        )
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
            result = price_tour(
                deps.rate_book, request, today=deps.clock.today(), settings=deps.pricing_settings
            )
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
        owner = thread_ref(config)
        if isinstance(result, StaffQuote):
            with tracing.span("save_quote", kind="tool") as span:
                saved = await deps.store.save_quote(
                    thread_ref=owner, quote=result, trace_id=trace_id
                )
                span.update(output={"quote_id": saved.quote_id})
            when = describe_date(request.start_date)
            messages.append(
                await say(
                    f"{opening(turn)}Here is your quote for {result.tour_name}, starting {when}, "
                    f"for {travellers_label(request.party)}. It comes from our current rates.",
                    config,
                )
            )
            messages += await show(
                f"quote-{saved.quote_id.lower()}",
                price_card(saved.quote_id, result, trip.year_inferred),
                config,
            )
            messages += await _suggestions(deps, request.tour_id, trip.destinations, owner, config)
            return {"messages": messages, "last_quote_id": saved.quote_id, "last_question": None}
        return await _no_price(deps, result, turn, owner, trace_id, config)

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
    notice = HandoffNotice(
        id="root",
        title="A specialist will confirm your price",
        body=(
            "We've saved your trip details. "
            "One of our team will check the rates and get back to you."
        ),
        reference=enquiry.enquiry_id,
    )
    messages += await show(f"handoff-{enquiry.enquiry_id.lower()}", notice, config)
    return {"messages": messages, "last_question": None}
