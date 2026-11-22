"""Trip details: merging extractions, classification and the discovery policy (R1)."""

from __future__ import annotations

from datetime import date

import pytest

from app.agent.trip import MissingField, TripDetails, TripUpdate, merge_trip, next_missing

TODAY = date(2026, 11, 19)


def _merge(trip: TripDetails, **update: object) -> TripDetails:
    return merge_trip(trip, TripUpdate(**update), today=TODAY, tour_category=_category)  # type: ignore[arg-type]


def _category(tour_id: str) -> str | None:
    return {"T01": "Day tour", "T09": "Round trip", "T05": "Day tour"}.get(tour_id)


def test_quick_booker_needs_nothing_more() -> None:
    trip = _merge(
        TripDetails(), tour_id="T01", adults=2, child_ages=(), date_text="10 January 2027"
    )
    assert next_missing(trip) is None
    assert trip.start_date == date(2027, 1, 10)
    assert trip.trip_type == "day_tour"
    assert trip.traveller_type == "couple"


def test_adults_only_means_no_children() -> None:
    """Regression (live S02): 'for 2 adults' with no children mentioned is a full party."""
    trip = _merge(TripDetails(), tour_id="T01", adults=2, date_text="10 January 2027")
    assert trip.child_ages == ()
    assert trip.traveller_type == "couple"
    assert next_missing(trip) is None


def test_children_mentioned_later_still_count() -> None:
    trip = _merge(TripDetails(), adults=2)
    with_kids = _merge(trip, child_ages=(7, 10))
    assert with_kids.child_ages == (7, 10)
    assert with_kids.traveller_type == "family"


def test_facts_from_earlier_turns_are_kept() -> None:
    first = _merge(TripDetails(), adults=2, child_ages=(7, 10))
    second = _merge(first, tour_id="T09", date_text="12 April 2027")
    assert second.adults == 2
    assert second.child_ages == (7, 10)
    assert second.traveller_type == "family"
    assert second.trip_type == "multi_day"
    assert next_missing(second) is None


def test_total_versus_added_adults() -> None:
    trip = _merge(TripDetails(), adults=2)
    assert _merge(trip, adults=4, adults_change="set").adults == 4
    assert _merge(trip, adults=2, adults_change="add").adults == 4
    assert _merge(trip, adults=4).adults == 4  # a bare number is the new total


@pytest.mark.parametrize(
    ("adults", "ages", "expected"),
    [
        (1, (), "solo"),
        (2, (), "couple"),
        (4, (), "group"),
        (2, (5,), "family"),
        (1, (3,), "family"),
    ],
)
def test_traveller_type_is_derived(adults: int, ages: tuple[int, ...], expected: str) -> None:
    assert _merge(TripDetails(), adults=adults, child_ages=ages).traveller_type == expected


def test_explicit_traveller_type_wins() -> None:
    trip = _merge(TripDetails(), adults=2, child_ages=(), traveller_type="group")
    assert trip.traveller_type == "group"


def test_ambiguous_date_blocks_pricing_until_confirmed() -> None:
    trip = _merge(TripDetails(), tour_id="T01", adults=2, child_ages=(), date_text="10/01/2027")
    assert trip.start_date is None
    assert next_missing(trip) is MissingField.CONFIRM_DATE
    confirmed = _merge(trip, date_text="10 January 2027")
    assert confirmed.start_date == date(2027, 1, 10)
    assert confirmed.date_candidates == ()
    assert next_missing(confirmed) is None


def test_children_without_ages_must_be_asked() -> None:
    trip = _merge(
        TripDetails(), tour_id="T09", adults=2, children_without_ages=2, date_text="12 April 2027"
    )
    assert next_missing(trip) is MissingField.CHILD_AGES


def test_discovery_order_is_tour_then_party_then_date() -> None:
    assert next_missing(TripDetails()) is MissingField.TOUR
    with_tour = _merge(TripDetails(), tour_id="T01")
    assert next_missing(with_tour) is MissingField.PARTY
    with_party = _merge(with_tour, adults=2, child_ages=())
    assert next_missing(with_party) is MissingField.DATE


def test_past_date_is_not_kept() -> None:
    trip = _merge(
        TripDetails(), tour_id="T01", adults=2, child_ages=(), date_text="1 November 2026"
    )
    assert trip.start_date is None
    assert trip.date_in_past is True
    assert next_missing(trip) is MissingField.DATE


def test_infant_only_children_still_count_as_family() -> None:
    trip = _merge(
        TripDetails(), tour_id="T05", adults=2, child_ages=(1,), date_text="15 March 2027"
    )
    assert trip.traveller_type == "family"
    assert next_missing(trip) is None


def test_custom_trip_type() -> None:
    trip = _merge(
        TripDetails(), trip_type="custom", destinations=("kandy", "ella"), duration_days=10
    )
    assert trip.trip_type == "custom"
    assert trip.destinations == ("kandy", "ella")
