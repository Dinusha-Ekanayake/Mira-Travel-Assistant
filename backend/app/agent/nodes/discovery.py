"""discovery: ask the single most useful question, and always show something useful (R1)."""

from __future__ import annotations

from typing import Any

from langchain_core.messages import AnyMessage
from langchain_core.runnables import RunnableConfig

from app.agent.dates import describe_date
from app.agent.deps import GraphDeps
from app.agent.nodes.common import get_trip, opening, say, show
from app.agent.planner import rank_tours
from app.agent.state import MiraState
from app.agent.trip import MissingField, TripDetails, next_missing
from app.content.models import Document
from app.ui.catalog import Accent, Action, EventAction, TourCard, TravellerPicker

_ACCENTS: tuple[Accent, ...] = ("teal", "leaf", "sky", "sun", "coral")
GREETING = (
    "Hello, I'm Mira from Ceylon Compass Holidays. I can suggest tours, answer questions "
    "about them and prepare a price from our rates."
)


def tour_card(doc: Document, index: int = 0, *, selectable: bool = True) -> TourCard:
    overview = next((s for s in doc.sections if s.heading == "Overview"), doc.sections[0])
    return TourCard(
        id="root",
        tour_id=doc.doc_id,
        title=doc.title,
        duration=doc.duration or "",
        category=doc.category,
        summary=overview.text[:400],
        accent=_ACCENTS[index % len(_ACCENTS)],
        source_id=overview.section_id,
        action=Action(event=EventAction(name="select_tour", context={"tourId": doc.doc_id}))
        if selectable
        else None,
    )


def _picker(trip: TripDetails, ask_date: bool) -> TravellerPicker:
    return TravellerPicker(
        id="root",
        title="Who is travelling?" if trip.adults is None else "Your trip",
        adults=trip.adults or 2,
        child_ages=list(trip.child_ages or ()),
        start_date=trip.start_date.isoformat() if trip.start_date else None,
        ask_date=ask_date,
        submit_label="Get my price",
    )


def make_discovery(deps: GraphDeps) -> Any:
    async def discovery(state: MiraState, config: RunnableConfig) -> dict[str, Any]:
        trip = get_trip(state)
        turn = state.get("turn") or {}
        asked = int(state.get("questions_asked") or 0)
        missing = next_missing(trip)
        prefix = opening(turn) + (f"{GREETING} " if turn.get("intent") == "greeting" else "")
        messages: list[AnyMessage] = []
        updates: dict[str, Any] = {}

        if missing is MissingField.TOUR:
            ranking = rank_tours(
                deps.catalogue,
                text=str(turn.get("text", "")),
                destinations=trip.destinations,
                duration_days=trip.duration_days,
            )
            if ranking.firm_choice:
                doc = deps.catalogue.public_document(ranking.firm_choice)
                assert doc is not None
                updates["trip"] = trip.model_copy(update={"tour_id": doc.doc_id}).model_dump(
                    mode="json"
                )
                question = "Who is travelling, and when would you like to start?"
                messages.append(
                    await say(f"{prefix}The closest match is {doc.title}. {question}", config)
                )
                messages += await show(f"tour-{doc.doc_id.lower()}", tour_card(doc), config)
                messages += await show("party", _picker(trip, ask_date=True), config)
            elif ranking.suggestions and turn.get("intent") != "greeting":
                question = "Which of these would you like?"
                messages.append(await say(f"{prefix}Here are tours that fit. {question}", config))
                for i, s in enumerate(ranking.suggestions):
                    doc = deps.catalogue.public_document(s.tour_id)
                    if doc:
                        messages += await show(
                            f"tour-{doc.doc_id.lower()}", tour_card(doc, i), config
                        )
            else:
                question = (
                    "What kind of trip are you planning: a day tour or several days, and where?"
                )
                messages.append(await say(f"{prefix}{question}", config))
        elif missing in (MissingField.PARTY, MissingField.CHILD_AGES):
            question = (
                "How old are the children?"
                if missing is MissingField.CHILD_AGES
                else "Who is travelling?"
            )
            messages.append(await say(f"{prefix}{question}", config))
            messages += await show("party", _picker(trip, ask_date=trip.start_date is None), config)
        elif missing is MissingField.CONFIRM_DATE:
            options = " or ".join(describe_date(d) for d in trip.date_candidates)
            question = f"Just to check the date: did you mean {options}?"
            messages.append(await say(f"{prefix}{question}", config))
        else:  # date
            note = "That date has passed. " if trip.date_in_past else ""
            question = "When would you like to start?"
            messages.append(await say(f"{prefix}{note}{question}", config))
            messages += await show("party", _picker(trip, ask_date=True), config)

        return {
            "messages": messages,
            "questions_asked": asked + 1,
            "last_question": question,
            **updates,
        }

    return discovery
