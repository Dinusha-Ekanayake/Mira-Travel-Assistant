"""planner: custom trips and requests outside the catalogue. Never a price (plan section 3)."""

from __future__ import annotations

from typing import Any, Literal

from langchain_core.messages import AnyMessage
from langchain_core.runnables import RunnableConfig

from app.agent.deps import GraphDeps
from app.agent.nodes.common import get_trip, opening, saved_for, say, show, thread_ref
from app.agent.nodes.discovery import tour_card
from app.agent.planner import rank_tours
from app.agent.state import MiraState
from app.observability.tracing import get_tracing
from app.ui.catalog import HandoffNotice


def make_planner(deps: GraphDeps) -> Any:
    async def planner(state: MiraState, config: RunnableConfig) -> dict[str, Any]:
        trip = get_trip(state)
        turn = state.get("turn") or {}
        requested = turn.get("requested_experience")
        tracing = get_tracing()
        with tracing.span(
            "planner",
            kind="chain",
            input={"destinations": list(trip.destinations), "duration_days": trip.duration_days},
        ) as span:
            ranking = rank_tours(
                deps.catalogue,
                text=str(turn.get("text", "")),
                destinations=trip.destinations,
                duration_days=trip.duration_days,
            )
            span.update(output={"suggestions": [(s.tour_id, s.score) for s in ranking.suggestions]})

        kind: Literal["not_in_catalogue", "custom_trip"] = (
            "not_in_catalogue"
            if requested and turn.get("intent") != "custom_trip"
            else "custom_trip"
        )
        summary = {
            "destinations": list(trip.destinations),
            "duration_days": trip.duration_days,
            "adults": trip.adults,
            "child_ages": list(trip.child_ages or ()),
            "requested": requested,
            "closest_tours": [s.tour_id for s in ranking.suggestions],
        }
        with tracing.span("save_enquiry", kind="tool", input={"kind": kind}) as span:
            enquiry = await deps.store.save_enquiry(
                thread_ref=thread_ref(config),
                kind=kind,
                reason=kind,
                staff_flag=True,
                summary=summary,
                trace_id=tracing.current_trace_id(),
            )
            span.update(output={"enquiry_id": enquiry.enquiry_id})

        messages: list[AnyMessage] = []
        if kind == "not_in_catalogue":
            # Never repeat the model's paraphrase of the request in the company's voice.
            lead = "I don't see that in our published tours, so I can't describe or price it."
        else:
            lead = "We don't sell that exact trip as a package, so I won't put a price on it."
        if ranking.suggestions and kind == "custom_trip":
            lead += " These published tours come closest:"
        messages.append(await say(f"{opening(turn)}{lead}", config))
        if kind == "custom_trip":
            for i, s in enumerate(ranking.suggestions):
                doc = deps.catalogue.public_document(s.tour_id)
                if doc:
                    messages += await show(f"tour-{doc.doc_id.lower()}", tour_card(doc, i), config)
        notice = HandoffNotice(
            id="root",
            title="Our team can plan this for you",
            body="I've passed your request to a travel specialist, who will design it and "
            "confirm a price with you.",
            reference=enquiry.enquiry_id,
        )
        messages += await show(f"handoff-{enquiry.enquiry_id.lower()}", notice, config)
        return {"messages": messages, "last_question": None, **saved_for(turn)}

    return planner
