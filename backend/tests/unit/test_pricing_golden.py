"""Golden prices. Expected values are hand-calculated (docs/worked-quotes.md) or come
from the supplied starter cases, never from this code."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.pricing.engine import price_tour
from app.pricing.models import Party, QuoteRequest, StaffQuote
from app.rates.models import RateBook

pytestmark = pytest.mark.dataset

GOLDEN = [
    # case id, tour, start, adults, child ages, price, deposit, cost in LKR (None if not given)
    ("S02/Q-1041", "T01", date(2027, 1, 10), 2, (), 315, 315, 66_000),
    ("Q-1042/S13a", "T09", date(2027, 5, 3), 2, (), 2125, 532, 477_500),
    ("S03", "T09", date(2027, 4, 12), 2, (7, 10), 2965, 742, 667_000),
    ("S13b", "T09", date(2027, 5, 3), 4, (), 3640, 910, None),
    ("S15", "T05", date(2027, 3, 15), 2, (1,), 275, 275, None),
    ("Q-1044", "T08", date(2026, 12, 1), 2, (), 2505, 2505, 563_000),
]


@pytest.mark.parametrize(
    ("case", "tour", "start", "adults", "ages", "price", "deposit", "cost_lkr"),
    GOLDEN,
    ids=[g[0] for g in GOLDEN],
)
def test_golden_quotes(
    rate_book: RateBook,
    today: date,
    case: str,
    tour: str,
    start: date,
    adults: int,
    ages: tuple[int, ...],
    price: int,
    deposit: int,
    cost_lkr: int | None,
) -> None:
    request = QuoteRequest(
        tour_id=tour, start_date=start, party=Party(adults=adults, child_ages=ages)
    )
    result = price_tour(rate_book, request, today=today)
    assert isinstance(result, StaffQuote), result
    assert result.price_usd == Decimal(price)
    assert result.deposit_usd == Decimal(deposit)
    assert result.balance_usd == Decimal(price - deposit)
    if cost_lkr is not None:
        assert result.cost_lkr == Decimal(cost_lkr)


def test_mixed_currency_quote(rate_book: RateBook, today: date) -> None:
    """Wildlife Photography (T13): LKR costs plus the USD Cinnamon Wild Yala contract.
    LKR 400,000 / 300 + USD 4 nights x 125 = 1,833.33; / 0.75 = 2,444.44 -> 2,445."""
    request = QuoteRequest(tour_id="T13", start_date=date(2027, 5, 10), party=Party(adults=2))
    result = price_tour(rate_book, request, today=today)
    assert isinstance(result, StaffQuote), result
    assert result.cost_lkr == Decimal(400_000)
    assert result.cost_usd_native == Decimal(500)
    assert result.price_usd == Decimal(2445)
    assert result.deposit_usd == Decimal(612)


def test_staff_quote_records_provenance_and_margin(rate_book: RateBook, today: date) -> None:
    request = QuoteRequest(tour_id="T01", start_date=date(2027, 1, 10), party=Party(adults=2))
    result = price_tour(rate_book, request, today=today)
    assert isinstance(result, StaffQuote)
    assert result.cost_usd == Decimal("220.00")
    assert result.gross_profit_pct == Decimal("30.16")
    sources = {line.code: line.source for line in result.line_items}
    assert sources["guide"] == "Tours!F2"
    assert sources["vehicle"] == "Transport!D2"
    assert result.rate_book_sha256 == rate_book.source_sha256
    assert result.quoted_on == today
