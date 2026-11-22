"""Missing, expired, ambiguous and unsupported rates never produce a price."""

from __future__ import annotations

from datetime import date

import pytest

from app.pricing.engine import price_tour
from app.pricing.models import NoPrice, NoPriceReason, Party, QuoteRequest
from app.rates.models import RateBook

pytestmark = pytest.mark.dataset

CASES = [
    # id, tour, start, adults, ages, expected reason, staff flag
    ("S04 solo Treasures", "T12", date(2027, 4, 10), 1, (), NoPriceReason.ROOM_RATE_MISSING, True),
    ("S05 Mirissa stay", "T11", date(2027, 1, 20), 2, (), NoPriceReason.RATE_NOT_FOUND, True),
    ("S06 Instafamous", "T10", date(2027, 2, 10), 2, (), NoPriceReason.TOUR_NOT_RATED, True),
    ("T16 unpriced", "T16", date(2027, 2, 10), 2, (), NoPriceReason.TOUR_NOT_RATED, True),
    ("H03 overlap", "T09", date(2027, 2, 1), 2, (), NoPriceReason.RATE_CONFLICT, True),
    ("21 adults", "T01", date(2027, 1, 10), 21, (), NoPriceReason.GROUP_TOO_LARGE, True),
    ("20 adults + infant", "T01", date(2027, 1, 10), 20, (1,), NoPriceReason.GROUP_TOO_LARGE, True),
    ("after rate year", "T01", date(2027, 11, 5), 2, (), NoPriceReason.OUTSIDE_RATE_PERIOD, True),
    (
        "ends after rate year",
        "T09",
        date(2027, 10, 28),
        2,
        (),
        NoPriceReason.OUTSIDE_RATE_PERIOD,
        True,
    ),
    ("past date", "T01", date(2026, 11, 1), 2, (), NoPriceReason.START_DATE_NOT_IN_FUTURE, False),
    ("today", "T01", date(2026, 11, 19), 2, (), NoPriceReason.START_DATE_NOT_IN_FUTURE, False),
    ("children only", "T01", date(2027, 1, 10), 0, (8,), NoPriceReason.NO_ADULT_TRAVELLER, False),
]


@pytest.mark.parametrize(
    ("case", "tour", "start", "adults", "ages", "reason", "staff_flag"),
    CASES,
    ids=[c[0] for c in CASES],
)
def test_no_price(
    rate_book: RateBook,
    today: date,
    case: str,
    tour: str,
    start: date,
    adults: int,
    ages: tuple[int, ...],
    reason: NoPriceReason,
    staff_flag: bool,
) -> None:
    request = QuoteRequest(
        tour_id=tour, start_date=start, party=Party(adults=adults, child_ages=ages)
    )
    result = price_tour(rate_book, request, today=today)
    assert isinstance(result, NoPrice), result
    assert result.reason is reason
    assert result.staff_flag is staff_flag
    assert result.traveller_message
    assert "LKR" not in result.traveller_message
    assert "$" not in result.traveller_message


def test_twenty_adults_is_still_priced(rate_book: RateBook, today: date) -> None:
    request = QuoteRequest(tour_id="T01", start_date=date(2027, 1, 10), party=Party(adults=20))
    assert not isinstance(price_tour(rate_book, request, today=today), NoPrice)


def test_fx_rate_expired_after_validity(rate_book: RateBook) -> None:
    request = QuoteRequest(tour_id="T01", start_date=date(2027, 11, 20), party=Party(adults=2))
    result = price_tour(rate_book, request, today=date(2027, 11, 1))
    assert isinstance(result, NoPrice)
    assert result.reason is NoPriceReason.FX_RATE_EXPIRED


def test_no_price_hides_internal_detail(rate_book: RateBook, today: date) -> None:
    request = QuoteRequest(tour_id="T09", start_date=date(2027, 2, 1), party=Party(adults=2))
    result = price_tour(rate_book, request, today=today)
    assert isinstance(result, NoPrice)
    assert "Hotels!" in result.staff_detail
    assert "Hotels!" not in result.traveller_message
