"""input_guard and router nodes: understand the turn, update the trip.

The input guard is deterministic and runs before any model call: it ignores reruns
with no new traveller message, masks personal details, and catches prompt-injection
attempts and typed card numbers, which get scripted replies without a model call.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableConfig

from app.agent.dates import DateKind, parse_travel_date
from app.agent.deps import GraphDeps
from app.agent.events import parse_user_action
from app.agent.guardrails import check_input
from app.agent.nodes.common import get_trip, last_human, message_text, thread_ref
from app.agent.prompts import escape_data
from app.agent.router import Intent, RouterOutput, build_router_prompt, trace_router_output
from app.agent.state import MiraState
from app.agent.trip import MAX_CHILD_AGES, TripDetails, TripUpdate, merge_trip
from app.llm.client import LLMFailure
from app.observability.redaction import describe_user_text
from app.observability.tracing import get_tracing

MAX_INPUT_CHARS = 2_000
_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")
PARTY_NEEDS_ADULT = "Please include at least one adult (18 or over) in the party."
PARTY_BAD_AGES = "Please give each child's age as a whole number, for example 7."


def make_input_guard(deps: GraphDeps) -> Any:
    async def input_guard(state: MiraState, config: RunnableConfig) -> dict[str, Any]:
        human = last_human(state)
        if human is None or (human.id is not None and human.id == state.get("last_human_id")):
            # A rerun with no new traveller message (for example ``messages=[]``) must
            # not replay the last turn's side effects: end it here.
            with get_tracing().span("input_guard", kind="guardrail") as span:
                span.update(output={"stale_run": True})
            return {"turn": {"stale": True}}

        text = message_text(human)
        action = parse_user_action(text)
        update: dict[str, Any] = {"returning": False}
        guard: str | None = None
        model_text = text
        if action is None:
            checked = check_input(text)
            model_text = checked.masked
            if checked.card:
                guard = "card"
                # The API masks card details before the run starts; this replaces the
                # message again for any caller that reaches the graph another way.
                update["messages"] = [HumanMessage(id=human.id, content=checked.masked)]
            elif checked.injection:
                guard = "injection"
        turn = {
            "human_id": human.id,
            "text": model_text[:MAX_INPUT_CHARS],
            "action": action,
            "too_long": len(text) > MAX_INPUT_CHARS,
            "guard": guard,
        }
        update["turn"] = turn
        if not state.get("trip"):
            # New conversation: a returning visitor starts with what Mira already knows (R2).
            profile = await deps.visitors.load(thread_ref(config))
            if profile is not None and profile.trip:
                update.update(
                    trip=profile.trip, last_quote_id=profile.last_quote_id, returning=True
                )
        with get_tracing().span(
            "input_guard", kind="guardrail", input=describe_user_text(text)
        ) as span:
            span.update(
                output={
                    "action": action.get("name") if action else None,
                    "too_long": turn["too_long"],
                    "guard": guard,
                    "returning_visitor": update["returning"],
                }
            )
        return update

    return input_guard


def _summary(trip: TripDetails) -> str:
    """What Mira already knows, for the router (structured facts only, no free text)."""
    known = trip.model_dump(exclude_defaults=True, mode="json")
    return ", ".join(f"{k}={v}" for k, v in known.items()) or "nothing yet"


def _traced_summary(trip: TripDetails) -> dict[str, Any]:
    """The known facts a trace may record: place names the traveller gave become a count."""
    known = trip.model_dump(exclude_defaults=True, mode="json")
    if "destinations" in known:
        known["destinations"] = len(known["destinations"])
    return known


def _party_update(context: dict[str, Any]) -> tuple[TripUpdate, str | None]:
    """Normalise a TravellerPicker submission (untrusted: the browser can send anything).

    Ages 18 and over count as adults; a party over the cap is kept so the graph can
    hand it to a specialist; anything unreadable is re-asked with a clear message.
    """
    try:
        adults = int(context.get("adults", 0))
        ages_raw = str(context.get("childAges", "")).strip()
        ages = [int(a) for a in ages_raw.split(",") if a.strip()] if ages_raw else []
    except (TypeError, ValueError):
        return TripUpdate(), PARTY_BAD_AGES
    if adults < 0 or any(a < 0 or a > 120 for a in ages):
        return TripUpdate(), PARTY_BAD_AGES
    adults += sum(1 for a in ages if a >= 18)
    children = tuple(a for a in ages if a < 18)
    if adults < 1:
        return TripUpdate(), PARTY_NEEDS_ADULT
    start = str(context.get("startDate", "")).strip()
    return (
        TripUpdate(
            adults=min(adults, 100),
            adults_change="set",
            child_ages=children[:MAX_CHILD_AGES],
            date_text=start if _ISO.match(start) else None,
        ),
        None,
    )


def _action_update(
    action: dict[str, Any], deps: GraphDeps
) -> tuple[Intent, TripUpdate, str | None]:
    """Map a UI action (untrusted input from the browser) to a validated update."""
    name = action.get("name")
    context = action.get("context") or {}
    if not isinstance(context, dict):
        return Intent.UNCLEAR, TripUpdate(), None
    if name == "select_tour":
        tour = str(context.get("tourId", ""))
        if tour in deps.public_tour_ids:
            return Intent.DISCOVER, TripUpdate(tour_id=tour), None
        return Intent.UNCLEAR, TripUpdate(), None
    if name == "submit_party":
        update, notice = _party_update(context)
        return Intent.DISCOVER, update, notice
    if name in {"book_quote", "send_enquiry"}:
        return Intent.BOOK, TripUpdate(), None
    return Intent.UNCLEAR, TripUpdate(), None


def _retried_turn(turn: dict[str, Any], state: MiraState) -> dict[str, Any] | None:
    """For the ``retry`` action, this turn with the failed turn's input restored.

    The retry keeps its own message id (so a rerun without a new message stays a
    no-op) and names the failed message in ``retry_of``, so whatever that message
    already saved is shown again, never saved twice. None when nothing failed.
    """
    failed = state.get("failed_turn")
    if not failed:
        return None
    restored = {k: failed.get(k) for k in ("text", "action", "too_long", "guard")}
    return {**turn, **restored, "retry_of": failed.get("human_id")}


def make_router(deps: GraphDeps) -> Any:
    async def router(state: MiraState, config: RunnableConfig) -> dict[str, Any]:
        turn = dict(state.get("turn") or {})
        trip = get_trip(state)
        today: date = deps.clock.today()
        extra: dict[str, Any] = {
            "rule_change": False,
            "requested_experience": None,
            "question": None,
            "notice": None,
            "turn_tour_id": None,
        }

        action = turn.get("action") or {}
        if action.get("name") == "retry":
            # Re-run the request that failed, exactly as it was received; with nothing
            # to retry, the click is an ordinary unclear turn.
            turn = _retried_turn(turn, state) or turn
        if turn.get("action"):
            intent, update, notice = _action_update(turn["action"], deps)
            extra["notice"] = notice
        elif turn.get("too_long") or turn.get("guard"):
            intent, update = Intent.UNCLEAR, TripUpdate()
        else:
            result = await deps.llm.structured(
                name="router",
                route="fast",
                system=build_router_prompt(deps.catalogue, today.isoformat()),
                messages=[
                    {
                        "role": "user",
                        "content": (
                            f"Already known: {escape_data(_summary(trip))}\n"
                            f"Mira's last question: "
                            f"{escape_data(state.get('last_question') or 'none')}\n"
                            f"<traveller>{escape_data(str(turn.get('text', '')))}</traveller>"
                        ),
                    }
                ],
                output_model=RouterOutput,
                max_tokens=800,
                trace_input={
                    "known": _traced_summary(trip),
                    "last_question": state.get("last_question"),
                },
                trace_output=trace_router_output,
            )
            if isinstance(result, LLMFailure):
                intent, update = Intent.UNCLEAR, TripUpdate()
                extra["router_failure"] = result.reason
            elif result.intent is Intent.OFF_TOPIC:
                # Facts extracted from an off-topic message are not acted on.
                intent, update = Intent.OFF_TOPIC, TripUpdate()
            else:
                intent = result.intent
                update = result.to_update(deps.public_tour_ids)
                extra.update(
                    rule_change=result.rule_change_request,
                    requested_experience=(result.requested_experience or "")[:60] or None,
                    question=(result.question or "")[:300] or None,
                    turn_tour_id=update.tour_id,
                )

        if update.date_text:
            parsed = parse_travel_date(update.date_text, today=today)
            extra["date_unparsed"] = parsed.kind is DateKind.NONE
        merged = merge_trip(trip, update, today=today, tour_category=deps.tour_category)
        turn.update(intent=intent.value, **extra)
        return {"trip": merged.model_dump(mode="json"), "turn": turn}

    return router
