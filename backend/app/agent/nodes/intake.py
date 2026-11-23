"""input_guard and router nodes: understand the turn, update the trip."""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from langchain_core.runnables import RunnableConfig

from app.agent.deps import GraphDeps
from app.agent.events import parse_user_action
from app.agent.nodes.common import get_trip, last_user_text, thread_ref
from app.agent.router import Intent, RouterOutput, build_router_prompt
from app.agent.state import MiraState
from app.agent.trip import TripDetails, TripUpdate, merge_trip
from app.llm.client import LLMFailure
from app.observability.redaction import describe_user_text
from app.observability.tracing import get_tracing

MAX_INPUT_CHARS = 2_000
_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def make_input_guard(deps: GraphDeps) -> Any:
    async def input_guard(state: MiraState, config: RunnableConfig) -> dict[str, Any]:
        text = last_user_text(state)
        action = parse_user_action(text)
        turn = {
            "text": text[:MAX_INPUT_CHARS],
            "action": action,
            "too_long": len(text) > MAX_INPUT_CHARS,
        }
        update: dict[str, Any] = {"turn": turn, "returning": False}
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
                    "returning_visitor": update["returning"],
                }
            )
        return update

    return input_guard


def _summary(trip: TripDetails) -> str:
    """What Mira already knows, for the router (structured facts only, no free text)."""
    known = trip.model_dump(exclude_defaults=True, mode="json")
    return ", ".join(f"{k}={v}" for k, v in known.items()) or "nothing yet"


def _action_update(action: dict[str, Any], deps: GraphDeps) -> tuple[Intent, TripUpdate]:
    """Map a UI action (untrusted input from the browser) to a validated update."""
    name = action.get("name")
    context = action.get("context") or {}
    if not isinstance(context, dict):
        return Intent.UNCLEAR, TripUpdate()
    if name == "select_tour":
        tour = str(context.get("tourId", ""))
        if tour in deps.public_tour_ids:
            return Intent.DISCOVER, TripUpdate(tour_id=tour)
        return Intent.UNCLEAR, TripUpdate()
    if name == "submit_party":
        try:
            adults = int(context.get("adults", 0))
            ages_raw = str(context.get("childAges", "")).strip()
            ages = tuple(int(a) for a in ages_raw.split(",") if a.strip()) if ages_raw else ()
            start = str(context.get("startDate", "")).strip()
            update = TripUpdate(
                adults=adults if 1 <= adults <= 20 else None,
                adults_change="set",
                child_ages=tuple(a for a in ages if 0 <= a <= 17),
                date_text=start if _ISO.match(start) else None,
            )
        except (TypeError, ValueError):
            return Intent.UNCLEAR, TripUpdate()
        return Intent.DISCOVER, update
    if name in {"book_quote", "send_enquiry"}:
        return Intent.BOOK, TripUpdate()
    return Intent.UNCLEAR, TripUpdate()


def make_router(deps: GraphDeps) -> Any:
    async def router(state: MiraState, config: RunnableConfig) -> dict[str, Any]:
        turn = dict(state.get("turn") or {})
        trip = get_trip(state)
        today: date = deps.clock.today()
        extra: dict[str, Any] = {
            "rule_change": False,
            "requested_experience": None,
            "question": None,
        }

        if turn.get("action"):
            intent, update = _action_update(turn["action"], deps)
        elif turn.get("too_long"):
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
                            f"Already known: {_summary(trip)}\n"
                            f"Mira's last question: {state.get('last_question') or 'none'}\n"
                            f"<traveller>{turn.get('text', '')}</traveller>"
                        ),
                    }
                ],
                output_model=RouterOutput,
                max_tokens=800,
                trace_input={"known": _summary(trip), "last_question": state.get("last_question")},
            )
            if isinstance(result, LLMFailure):
                intent, update = Intent.UNCLEAR, TripUpdate()
                extra["router_failure"] = result.reason
            else:
                intent = result.intent
                update = result.to_update(deps.public_tour_ids)
                extra.update(
                    rule_change=result.rule_change_request,
                    requested_experience=(result.requested_experience or "")[:60] or None,
                    question=(result.question or "")[:300] or None,
                )

        merged = merge_trip(trip, update, today=today, tour_category=deps.tour_category)
        turn.update(intent=intent.value, **extra)
        return {"trip": merged.model_dump(mode="json"), "turn": turn}

    return router
