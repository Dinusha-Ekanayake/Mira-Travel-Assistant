"""Party sizes outside the UI's limits: normalised, validated or handed off, never a crash."""

from __future__ import annotations

import asyncio
import json
from datetime import date
from typing import Any

from langchain_core.messages import ToolMessage
from langchain_core.runnables import RunnableConfig, RunnableLambda

from app.agent.nodes.common import show
from app.agent.nodes.pricing_node import travellers_label
from app.agent.router import Intent, RouterOutput
from app.agent.trip import (
    TripDetails,
    TripUpdate,
    headcount,
    merge_trip,
    party_too_large,
    trip_fingerprint,
)
from app.pricing.models import Party
from app.ui.catalog import A2UI_OPERATIONS_KEY, TourCard
from tests.support.fake_llm import router_output

TODAY = date(2026, 11, 19)


def _merge(trip: TripDetails, update: TripUpdate) -> TripDetails:
    return merge_trip(trip, update, today=TODAY, tour_category=lambda _t: "Day tour")


def _router(**fields: Any) -> RouterOutput:
    return router_output(Intent.QUOTE, **fields)


def test_an_update_that_would_break_the_trip_is_dropped() -> None:
    trip = _merge(TripDetails(), TripUpdate(adults=90, adults_change="set"))
    after = _merge(trip, TripUpdate(adults=50, adults_change="add"))  # 140 > 100
    assert after == trip


def test_headcount_counts_everyone_and_the_cap_is_twenty() -> None:
    trip = TripDetails(adults=10, child_ages=(1, 5), children_without_ages=8)
    assert headcount(trip) == 20
    assert not party_too_large(trip)
    assert party_too_large(trip.model_copy(update={"children_without_ages": 9}))


def test_the_fingerprint_follows_what_the_price_depends_on() -> None:
    a = TripDetails(tour_id="T01", adults=2, child_ages=(7, 3), start_date=date(2027, 1, 10))
    b = a.model_copy(update={"child_ages": (3, 7), "destinations": ("kandy",)})
    assert trip_fingerprint(a) == trip_fingerprint(b)  # order and extras don't matter
    assert trip_fingerprint(a) != trip_fingerprint(a.model_copy(update={"adults": 3}))
    assert trip_fingerprint(a) != trip_fingerprint(
        a.model_copy(update={"start_date": date(2027, 1, 11)})
    )


def test_router_output_counts_grown_children_as_adults() -> None:
    update = _router(adults=1, child_ages=[7, 19, 18]).to_update(frozenset({"T01"}))
    assert (update.adults, update.child_ages) == (3, (7,))


def test_router_output_keeps_the_rest_when_an_age_is_unreadable() -> None:
    out = _router(tour_id="T01", adults=2, child_ages=[7, 250], date_text="10 January 2027")
    assert out.child_ages is None  # "ages unknown", not a failed extraction
    assert (out.tour_id, out.adults, out.date_text) == ("T01", 2, "10 January 2027")


def test_router_output_caps_absurd_counts() -> None:
    out = _router(adults=5000, children_without_ages=999)
    assert (out.adults, out.children_without_ages) == (100, 50)
    assert _router(adults=-3).adults is None


def test_long_traveller_labels_are_compressed_to_fit_the_card() -> None:
    label = travellers_label(Party(adults=2, child_ages=tuple([4, 11, 7] * 6)))
    assert label == "2 adults, 18 children aged 4-11"
    assert len(label) <= 80
    assert travellers_label(Party(adults=2, child_ages=(7, 10, 1))) == (
        "2 adults, 2 children (aged 7, 10), 1 infant"
    )


def test_a_card_that_fails_validation_becomes_a_status_card() -> None:
    def broken() -> TourCard:
        return TourCard(  # tour id breaks the catalogue pattern
            id="root",
            tour_id="X1",
            title="x",
            duration="1 day",
            summary="y",
            source_id="X1",
        )

    async def run(_: Any, config: RunnableConfig) -> list[Any]:
        return await show("tour-x1", broken, config)

    messages = asyncio.run(RunnableLambda(run).ainvoke(None, {}))
    result = messages[-1]
    assert isinstance(result, ToolMessage)
    ops = json.loads(str(result.content))[A2UI_OPERATIONS_KEY]
    shown = [c for op in ops for c in op.get("updateComponents", {}).get("components", [])]
    assert [c["component"] for c in shown] == ["StatusMessage"]
