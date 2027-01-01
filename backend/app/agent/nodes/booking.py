"""booking: start checkout for a quote the visitor owns, or pass a question to the team.

The booking form collects contact details and posts them straight to the checkout API,
so they never pass through this graph, the model or traces.
"""

from __future__ import annotations

from typing import Any

from langchain_core.messages import AnyMessage
from langchain_core.runnables import RunnableConfig

from app.agent.deps import GraphDeps
from app.agent.nodes.common import get_trip, saved_for, say, show, thread_ref
from app.agent.state import MiraState
from app.observability.tracing import get_tracing
from app.ui.catalog import BookingForm, HandoffNotice


def make_booking(deps: GraphDeps) -> Any:
    async def booking(state: MiraState, config: RunnableConfig) -> dict[str, Any]:
        turn = state.get("turn") or {}
        raw_action = turn.get("action")
        action: dict[str, Any] = raw_action if isinstance(raw_action, dict) else {}
        raw_context = action.get("context")
        context: dict[str, Any] = raw_context if isinstance(raw_context, dict) else {}
        owner = thread_ref(config)
        messages: list[AnyMessage] = []

        if action.get("name") == "send_enquiry":
            trip = get_trip(state)
            with get_tracing().span(
                "save_enquiry", kind="tool", input={"kind": "question"}
            ) as span:
                enquiry = await deps.store.save_enquiry(
                    thread_ref=owner,
                    kind="question",
                    reason="traveller_question",
                    staff_flag=True,
                    summary={
                        "trip": trip.model_dump(mode="json", exclude_defaults=True),
                        "topic": str(context.get("kind", "question")),
                    },
                    trace_id=get_tracing().current_trace_id(),
                )
                span.update(output={"enquiry_id": enquiry.enquiry_id})
            messages.append(
                await say(
                    "I've passed your question to our team. A travel specialist will reply to you "
                    "directly.",
                    config,
                )
            )
            notice = HandoffNotice(
                id="root",
                title="Question sent",
                body="Keep this reference if you contact us.",
                reference=enquiry.enquiry_id,
            )
            messages += await show(f"handoff-{enquiry.enquiry_id.lower()}", notice, config)
            return {"messages": messages, "last_question": None, **saved_for(turn)}

        quote_id = str(context.get("quoteId") or state.get("last_quote_id") or "")
        saved = await deps.store.get_quote(quote_id, thread_ref=owner) if quote_id else None
        if saved is None:
            messages.append(
                await say(
                    "I don't have a quote for you to book yet. Tell me the tour, who is travelling "
                    "and when, and I'll prepare one.",
                    config,
                )
            )
            return {"messages": messages, "last_question": None}

        public = saved.quote.traveller_view()
        booked = (
            await deps.bookings.confirmed_for_quote(saved.quote_id)
            if deps.bookings is not None
            else None
        )
        if booked is not None and booked.booking_ref:
            # Paid and confirmed already: show the booking, not a second payment form.
            messages.append(
                await say(
                    f"Your booking for {public.tour_name} is already confirmed. Your booking "
                    f"reference is {booked.booking_ref}. If you'd like to change anything, ask "
                    "me and I'll pass it to our team.",
                    config,
                )
            )
            return {"messages": messages, "last_quote_id": saved.quote_id, "last_question": None}

        pay_now = "the full amount" if public.payment_terms == "full" else "the deposit"
        messages.append(
            await say(
                f"Let's confirm {public.tour_name}. Add your details below and you'll pay "
                f"{pay_now} now. I'll check the price against today's rates before you pay.",
                config,
            )
        )
        form = BookingForm(
            id="root",
            quote_id=saved.quote_id,
            tour_name=public.tour_name,
            pay_now_usd=int(public.deposit_usd),
            payment_terms=public.payment_terms,
        )
        messages += await show(f"booking-{saved.quote_id.lower()}", form, config)
        return {"messages": messages, "last_quote_id": saved.quote_id, "last_question": None}

    return booking
