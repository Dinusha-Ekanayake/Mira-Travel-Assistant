"""discovery: ask the single most useful question, and always show something useful (R1).

By the third question with no tour chosen, the question comes with up to three
published tours, so the traveller always has something concrete to react to (plan R1:
a useful result by question three).
"""

from __future__ import annotations

from typing import Any

from langchain_core.messages import AnyMessage
from langchain_core.runnables import RunnableConfig

from app.agent.dates import describe_date
from app.agent.deps import GraphDeps
from app.agent.jev import JevCandidate, sanitize_preferences
from app.agent.nodes.common import get_trip, opening, say, show
from app.agent.planner import Ranking, expand_destinations, rank_tours, tour_days
from app.agent.state import MiraState
from app.agent.trip import MissingField, TripDetails, TripUpdate, merge_trip, next_missing
from app.content.models import DocType, Document
from app.observability.tracing import get_tracing
from app.ui.catalog import Accent, Action, EventAction, TourCard, TravellerPicker

_ACCENTS: tuple[Accent, ...] = ("teal", "leaf", "sky", "sun", "coral")
GREETING = (
    "Hello, I'm Mira from Ceylon Compass Holidays. I can suggest tours, answer questions "
    "about them and prepare a price from our rates."
)
DATE_HELP = "I couldn't read that date. Could you write it like 10 January 2027?"
SHOW_TOURS_FROM_QUESTION = 3  # the third question comes with tours to look at
# A day tour, a week and a longer tour, for when nothing narrows the choice yet.
_STARTER_TOURS = ("T01", "T09", "T10")
_PICKER_MAX_ADULTS = 20
_PICKER_MAX_CHILDREN = 10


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


def _picker(trip: TripDetails, ask_date: bool) -> TravellerPicker | None:
    """The party picker, or None when the party is more than the picker can hold."""
    ages = list(trip.child_ages or ())
    if (trip.adults or 0) > _PICKER_MAX_ADULTS or len(ages) > _PICKER_MAX_CHILDREN:
        return None
    return TravellerPicker(
        id="root",
        title="Who is travelling?" if trip.adults is None else "Your trip",
        adults=trip.adults or 2,
        child_ages=ages,
        start_date=trip.start_date.isoformat() if trip.start_date else None,
        ask_date=ask_date,
        submit_label="Get my price",
    )


async def _show_picker(trip: TripDetails, ask_date: bool, config: RunnableConfig) -> list[Any]:
    picker = _picker(trip, ask_date)
    return await show("party", picker, config) if picker is not None else []


def _fallback_tours(deps: GraphDeps, trip: TripDetails) -> list[Document]:
    """Up to three published tours when the traveller's words matched none."""
    ranking = rank_tours(
        deps.catalogue, text="", destinations=trip.destinations, duration_days=trip.duration_days
    )
    docs = [deps.catalogue.public_document(s.tour_id) for s in ranking.suggestions]
    found = [d for d in docs if d is not None]
    if found:
        return found[:3]
    starters = [deps.catalogue.public_document(t) for t in _STARTER_TOURS]
    picked = [d for d in starters if d is not None]
    if trip.duration_days is not None:
        wanted = trip.duration_days
        picked.sort(key=lambda d: abs((tour_days(d) or wanted) - wanted))
    return picked[:3]


async def _jev_choice(deps: GraphDeps, trip: TripDetails, ranking: Ranking) -> str | None:
    """Ask Jev to break a tie between eligible tours; None keeps the normal choices.

    Only when Jev is enabled, there are at least two eligible published tours and no
    firm match, and the traveller gave something Jev can judge on. The answer is used
    only if it names one of those tours.
    """
    if deps.jev is None or ranking.firm_choice is not None or len(ranking.suggestions) < 2:
        return None
    public = deps.catalogue.public_documents(DocType.TOUR)
    known = frozenset(d for doc in public for d in doc.destinations)
    preferences = sanitize_preferences(
        destinations=expand_destinations(trip.destinations),
        known_destinations=known,
        duration_days=trip.duration_days,
        trip_type=trip.trip_type,
        traveller_type=trip.traveller_type,
        adults=trip.adults,
        children=len(trip.child_ages or ()),
    )
    if not preferences.informative:
        return None
    docs = [deps.catalogue.public_document(s.tour_id) for s in ranking.suggestions]
    candidates = [JevCandidate.from_document(d) for d in docs if d is not None]
    with get_tracing().span(
        "jev", kind="tool", input={"candidates": [c.tour_id for c in candidates]}
    ) as span:
        decision = await deps.jev.choose(preferences, candidates)
        span.update(
            output={
                "outcome": decision.outcome,
                "choice": decision.choice,
                "latency_ms": decision.latency_ms,
            }
        )
    if decision.outcome == "chosen" and decision.choice in {c.tour_id for c in candidates}:
        return decision.choice
    return None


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
            firm_id = ranking.firm_choice
            if firm_id is None and turn.get("intent") != "greeting":
                firm_id = await _jev_choice(deps, trip, ranking)
            firm = deps.catalogue.public_document(firm_id) if firm_id else None
            if firm is not None:
                # Merged like any other update, so the trip type follows the tour.
                chosen = merge_trip(
                    trip,
                    TripUpdate(tour_id=firm.doc_id),
                    today=deps.clock.today(),
                    tour_category=deps.tour_category,
                )
                updates["trip"] = chosen.model_dump(mode="json")
                question = "Who is travelling, and when would you like to start?"
                messages.append(
                    await say(f"{prefix}The closest match is {firm.title}. {question}", config)
                )
                messages += await show(f"tour-{firm.doc_id.lower()}", tour_card(firm), config)
                messages += await _show_picker(chosen, True, config)
            elif ranking.suggestions and turn.get("intent") != "greeting":
                question = "Which of these would you like?"
                messages.append(await say(f"{prefix}Here are tours that fit. {question}", config))
                for i, s in enumerate(ranking.suggestions):
                    doc = deps.catalogue.public_document(s.tour_id)
                    if doc:
                        messages += await show(
                            f"tour-{doc.doc_id.lower()}", tour_card(doc, i), config
                        )
            elif asked + 1 >= SHOW_TOURS_FROM_QUESTION:
                question = "Do any of these appeal, or what would you like to see?"
                messages.append(
                    await say(
                        f"{prefix}Here are a few of our tours to start from. {question}", config
                    )
                )
                for i, doc in enumerate(_fallback_tours(deps, trip)):
                    messages += await show(f"tour-{doc.doc_id.lower()}", tour_card(doc, i), config)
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
            messages += await _show_picker(trip, trip.start_date is None, config)
        elif missing is MissingField.CONFIRM_DATE:
            options = " or ".join(describe_date(d) for d in trip.date_candidates)
            question = f"Just to check the date: did you mean {options}?"
            messages.append(await say(f"{prefix}{question}", config))
        else:  # date
            if turn.get("date_unparsed"):
                question = DATE_HELP
            else:
                note = "That date has passed. " if trip.date_in_past else ""
                question = f"{note}When would you like to start?"
            messages.append(await say(f"{prefix}{question}", config))
            messages += await _show_picker(trip, True, config)

        return {
            "messages": messages,
            "questions_asked": asked + 1,
            "last_question": question,
            **updates,
        }

    return discovery
