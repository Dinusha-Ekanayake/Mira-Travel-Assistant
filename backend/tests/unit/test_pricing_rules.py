"""Individual pricing rules and invariants."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st

from app.pricing.engine import price_tour
from app.pricing.models import MAX_EXTRA_BEDS_PER_ROOM, Party, QuoteRequest, StaffQuote
from app.rates.models import RateBook

pytestmark = pytest.mark.dataset


def _quote(book: RateBook, today: date, tour: str, start: date, party: Party) -> StaffQuote:
    result = price_tour(
        book, QuoteRequest(tour_id=tour, start_date=start, party=party), today=today
    )
    assert isinstance(result, StaffQuote), result
    return result


@pytest.mark.parametrize(("days_ahead", "full"), [(29, True), (30, True), (31, False)])
def test_full_payment_window_is_inclusive(
    rate_book: RateBook, today: date, days_ahead: int, full: bool
) -> None:
    q = _quote(rate_book, today, "T09", today + timedelta(days=days_ahead), Party(adults=2))
    assert (q.deposit_usd == q.price_usd) is full
    assert (q.balance_due_date is None) is full


def test_balance_due_thirty_days_before_start(rate_book: RateBook, today: date) -> None:
    q = _quote(rate_book, today, "T09", date(2027, 5, 3), Party(adults=2))
    assert q.balance_due_date == date(2027, 4, 3)


def test_child_aged_twelve_pays_adult_rates(rate_book: RateBook, today: date) -> None:
    start = date(2027, 1, 10)
    with_teen = _quote(rate_book, today, "T01", start, Party(adults=2, child_ages=(12,)))
    three_adults = _quote(rate_book, today, "T01", start, Party(adults=3))
    assert with_teen.price_usd == three_adults.price_usd


def test_infant_is_free(rate_book: RateBook, today: date) -> None:
    start = date(2027, 3, 15)
    with_infant = _quote(rate_book, today, "T05", start, Party(adults=2, child_ages=(1,)))
    adults_only = _quote(rate_book, today, "T05", start, Party(adults=2))
    assert with_infant.cost_lkr == adults_only.cost_lkr


def test_odd_adult_takes_a_single_room(rate_book: RateBook, today: date) -> None:
    q = _quote(rate_book, today, "T09", date(2027, 5, 3), Party(adults=3))
    rooms = {(line.code, line.quantity) for line in q.line_items if line.code.startswith("room_")}
    # Two nights at each of the three hotels: one double and one single per night.
    assert ("room_double", Decimal(2)) in rooms
    assert ("room_single", Decimal(2)) in rooms


def test_four_travellers_use_a_van(rate_book: RateBook, today: date) -> None:
    q = _quote(rate_book, today, "T01", date(2027, 1, 10), Party(adults=2, child_ages=(5, 8)))
    assert q.vehicle == "Van"


def test_zero_entrance_fee_is_valid(rate_book: RateBook, today: date) -> None:
    q = _quote(rate_book, today, "T04", date(2027, 1, 10), Party(adults=2))
    entrance = [line for line in q.line_items if line.code == "entrance_adult"]
    assert entrance
    assert entrance[0].amount == Decimal(0)


def test_traveller_view_exposes_only_public_fields(rate_book: RateBook, today: date) -> None:
    q = _quote(rate_book, today, "T09", date(2027, 5, 3), Party(adults=2))
    public = q.traveller_view().model_dump()
    assert public["price_usd"] == Decimal(2125)
    assert public["deposit_usd"] == Decimal(532)
    forbidden = {
        "cost_lkr",
        "cost_usd",
        "cost_usd_native",
        "gross_profit_pct",
        "line_items",
        "margin_applied",
        "settings_snapshot",
    }
    assert not forbidden & set(public)
    assert "1591" not in str(public)


@settings(max_examples=60, deadline=None)
@given(
    adults=st.integers(min_value=1, max_value=8),
    child_ages=st.lists(st.integers(min_value=0, max_value=17), max_size=4),
    tour=st.sampled_from(["T01", "T02", "T05", "T09", "T08"]),
)
def test_price_invariants(
    rate_book: RateBook, adults: int, child_ages: list[int], tour: str
) -> None:
    today = date(2026, 11, 19)
    party = Party(adults=adults, child_ages=tuple(child_ages))
    rooms = party.rated_adults // 2 + party.rated_adults % 2
    # Parties needing more extra beds than the rooms take are handed off (rooming test).
    assume(tour in {"T01", "T02", "T05"} or party.rated_children <= rooms * MAX_EXTRA_BEDS_PER_ROOM)
    q = _quote(rate_book, today, tour, date(2027, 5, 10), party)
    assert q.price_usd % 5 == 0
    assert 0 < q.deposit_usd <= q.price_usd
    assert q.deposit_usd == q.deposit_usd.to_integral_value()
    assert q.price_usd >= q.cost_usd
    expected_margin = Decimal("30") if tour in {"T01", "T02", "T05"} else Decimal("25")
    assert q.gross_profit_pct >= expected_margin
