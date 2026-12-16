"""Second-pass pricing and import fixes: each test pins one bug that used to slip through."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from app.pricing.engine import price_tour
from app.pricing.models import (
    MAX_EXTRA_BEDS_PER_ROOM,
    NoPrice,
    NoPriceReason,
    Party,
    QuoteRequest,
    StaffQuote,
)
from app.rates.loader import load_rate_book
from app.rates.models import ImportIssueCode, IssueSeverity, RateBook, VehicleBand
from app.rates.product_sheets import suspected_hotel_ids
from tests.support.workbook import HOTEL_ROWS, TOUR_ROWS, D, WorkbookSpec, build_workbook

TODAY = date(2026, 11, 19)


def _quote(book: RateBook, tour: str, start: date, adults: int, ages: tuple[int, ...] = ()) -> Any:
    party = Party(adults=adults, child_ages=ages)
    return price_tour(book, QuoteRequest(tour_id=tour, start_date=start, party=party), today=TODAY)


def _book(tmp_path: Path, **spec: Any) -> RateBook:
    return load_rate_book(build_workbook(tmp_path / "rates.xlsx", WorkbookSpec(**spec)))


def _issues(book: RateBook, code: ImportIssueCode) -> list[str]:
    return [f"{i.location}: {i.message}" for i in book.issues if i.code is code]


# Rooming -------------------------------------------------------------------------------


@pytest.mark.dataset
def test_one_adult_with_six_children_is_handed_off(rate_book: RateBook) -> None:
    """Regression: T07 priced one single room with six extra beds."""
    result = _quote(rate_book, "T07", date(2027, 5, 10), 1, (3, 4, 5, 6, 7, 8))
    assert isinstance(result, NoPrice), result
    assert result.reason is NoPriceReason.ROOMING_UNSUPPORTED
    assert result.staff_flag is True
    assert "6 children" in result.staff_detail
    assert "room" in result.traveller_view().message


@pytest.mark.dataset
@pytest.mark.parametrize(
    ("adults", "ages", "priced"),
    [
        (2, (7, 10), True),  # S03: one double with two extra beds
        (1, (5, 9), True),  # a single parent: two extra beds in one room
        (1, (4, 5, 6), False),
        (4, (3, 4, 5, 6), True),  # two doubles, two beds each
        (2, (3, 4, 5), False),
        (2, (1, 1, 5, 6), True),  # infants need no bed
        (2, (12, 13, 5, 6), True),  # teenagers take adult places, so a second double
    ],
)
def test_extra_bed_limit_per_room(
    rate_book: RateBook, adults: int, ages: tuple[int, ...], priced: bool
) -> None:
    assert MAX_EXTRA_BEDS_PER_ROOM == 2
    result = _quote(rate_book, "T09", date(2027, 5, 10), adults, ages)
    assert isinstance(result, StaffQuote) is priced, result


@pytest.mark.dataset
def test_rooming_limit_does_not_apply_to_day_tours(rate_book: RateBook) -> None:
    assert isinstance(_quote(rate_book, "T01", date(2027, 1, 10), 1, (4, 5, 6, 7, 8)), StaffQuote)


# Not-launched costing rows -------------------------------------------------------------


@pytest.mark.dataset
def test_not_launched_costing_row_is_never_priced(rate_book: RateBook) -> None:
    """T15's row says "New version - not launched yet": even if its page were published,
    the engine itself must refuse it."""
    assert rate_book.tours["T15"].not_launched
    result = _quote(rate_book, "T15", date(2027, 5, 10), 2)
    assert isinstance(result, NoPrice)
    assert result.reason is NoPriceReason.TOUR_NOT_LAUNCHED
    assert result.staff_flag is True
    assert "Tours!K15" in result.staff_detail
    assert any("T15" in m for m in _issues(rate_book, ImportIssueCode.TOUR_NOT_LAUNCHED))
    launched = [t for t, row in rate_book.tours.items() if row.not_launched]
    assert launched == ["T15"]


def test_not_launched_note_on_synthetic_row(tmp_path: Path) -> None:
    rows = [(*TOUR_ROWS[1][:-1], "Pre-launch costing, not launched")]
    book = _book(tmp_path, tours=[TOUR_ROWS[0], *rows])
    result = _quote(book, "T20", date(2027, 5, 10), 2)
    assert isinstance(result, NoPrice)
    assert result.reason is NoPriceReason.TOUR_NOT_LAUNCHED


# Q-1043 regression -----------------------------------------------------------------------


@pytest.mark.dataset
def test_q1043_sample_omits_the_child_extra_beds(rate_book: RateBook) -> None:
    """docs/worked-quotes.md: the emailed Q-1043 ($2,680 / $670) leaves out LKR 64,000 of
    extra beds. The engine charges them and gives the S03 figures ($2,965 / $742)."""
    quote = _quote(rate_book, "T09", date(2027, 4, 12), 2, (7, 10))
    assert isinstance(quote, StaffQuote)
    assert (quote.price_usd, quote.deposit_usd) == (Decimal(2965), Decimal(742))
    assert quote.price_usd != Decimal(2680)
    beds = sum(line.amount for line in quote.line_items if line.code == "room_extra_bed")
    assert beds == Decimal(64_000)
    # Without the beds the workbook gives exactly the sample's figure.
    without_beds = (quote.cost_lkr - beds) / Decimal(300) / Decimal("0.75")
    assert without_beds == Decimal(2680)


# Request model and traveller view ------------------------------------------------------


@pytest.mark.parametrize("tour_id", ["T01", "T99", "T100", "T999"])
def test_request_accepts_two_and_three_digit_ids(tour_id: str) -> None:
    QuoteRequest(tour_id=tour_id, start_date=date(2027, 1, 10), party=Party(adults=1))


@pytest.mark.parametrize("tour_id", ["T1", "T1000", "T-13", "t01", "X01"])
def test_request_rejects_other_ids(tour_id: str) -> None:
    with pytest.raises(ValidationError):
        QuoteRequest(tour_id=tour_id, start_date=date(2027, 1, 10), party=Party(adults=1))


@pytest.mark.dataset
def test_traveller_view_separates_teenagers_from_children(rate_book: RateBook) -> None:
    """Regression: a 14-year-old charged as an adult was counted under "children"."""
    quote = _quote(rate_book, "T01", date(2027, 1, 10), 2, (14, 8, 1))
    assert isinstance(quote, StaffQuote)
    public = quote.traveller_view()
    assert (public.adults, public.children, public.children_at_adult_rate, public.infants) == (
        2,
        1,
        1,
        1,
    )


# Zero price guard ------------------------------------------------------------------------


def test_zero_cost_is_refused_before_dividing(tmp_path: Path) -> None:
    """A free day tour with a zero-rate vehicle used to raise ZeroDivisionError while
    computing gross profit, before the old non-positive-price check could run."""
    tours = [("T01", "Free walk", "Day tour", 1, 0, 0, 0, 0, 0, "–", None)]
    book = _book(tmp_path, tours=tours)
    free_car = VehicleBand.model_construct(
        name="Car", min_travellers=1, max_travellers=20, per_day_lkr=Decimal(0), source="x"
    )
    book = book.model_copy(update={"vehicles": (free_car,)})
    result = _quote(book, "T01", date(2027, 1, 10), 2)
    assert isinstance(result, NoPrice)
    assert result.reason is NoPriceReason.TOUR_DATA_INCONSISTENT


# Duplicate tour rows -------------------------------------------------------------------


def _tour(tour_id: str, **changes: Any) -> tuple[Any, ...]:
    names = ["id", "name", "type", "days", "nights", "guide", "ea", "ec", "meals", "hotels", "n"]
    row = dict(zip(names, TOUR_ROWS[1], strict=True)) | {"id": tour_id} | changes
    return tuple(row[n] for n in names)


def test_three_rows_with_one_id_are_all_dropped(tmp_path: Path) -> None:
    """Regression: A, B, C with the same id kept C while saying "neither row is used"."""
    book = _book(tmp_path, tours=[TOUR_ROWS[0], _tour("T20"), _tour("T20"), _tour("T-20")])
    assert "T20" not in book.tours
    messages = _issues(book, ImportIssueCode.DUPLICATE_ROW)
    assert messages == [
        "Tours!3 & Tours!4 & Tours!5: tour T20 appears on 3 rows; none of them is used, "
        "so it cannot be priced"
    ]
    result = _quote(book, "T20", date(2027, 5, 10), 2)
    assert isinstance(result, NoPrice)
    assert result.reason is NoPriceReason.TOUR_NOT_RATED


def test_duplicate_of_a_rejected_row_is_not_accepted(tmp_path: Path) -> None:
    """Regression: when the first row was rejected (bad shape), the second copy was used."""
    bad_first = _tour("T20", days=5)
    book = _book(tmp_path, tours=[TOUR_ROWS[0], bad_first, _tour("T20")])
    assert "T20" not in book.tours
    assert len(_issues(book, ImportIssueCode.DUPLICATE_ROW)) == 1
    assert "T01" in book.tours


# Hotel rows with a malformed id ---------------------------------------------------------


def _hotel_row(hotel_id: str, **changes: Any) -> tuple[Any, ...]:
    names = ["id", "name", "season", "from", "to", "double", "single", "extra", "notes"]
    row = dict(zip(names, HOTEL_ROWS[0], strict=True)) | {"id": hotel_id} | changes
    return tuple(row[n] for n in names)


@pytest.mark.parametrize("typo", ["h01", "H 01", "H\t01", "H1", "HO1", "H-01", "H001"])
def test_row_with_a_near_miss_hotel_id_blocks_that_hotel(tmp_path: Path, typo: str) -> None:
    conflicting = _hotel_row(typo, double=999_000, **{"from": D(2027, 5, 1)})
    book = _book(tmp_path, hotels=[_hotel_row("H01"), conflicting])
    assert "H01" in book.blocked_hotels
    assert any(repr(typo) in m for m in _issues(book, ImportIssueCode.HOTEL_BLOCKED))
    result = _quote(book, "T20", date(2027, 5, 10), 2)
    assert isinstance(result, NoPrice)
    assert result.reason is NoPriceReason.RATE_INVALID


def test_unrelated_malformed_hotel_id_only_warns(tmp_path: Path) -> None:
    book = _book(tmp_path, hotels=[_hotel_row("H01"), _hotel_row("Hotel X")])
    assert book.blocked_hotels == {}
    [issue] = [i for i in book.issues if "Hotel X" in i.message]
    assert issue.code is ImportIssueCode.UNPARSEABLE_CELL
    assert issue.severity is IssueSeverity.WARNING
    assert isinstance(_quote(book, "T20", date(2027, 5, 10), 2), StaffQuote)


def test_suspected_hotel_ids() -> None:
    known = {"H01", "H03", "H13"}
    assert suspected_hotel_ids("h03", known) == {"H03"}
    assert suspected_hotel_ids("H3", known) == {"H03"}
    assert suspected_hotel_ids("HI3", known) == {"H13"}
    assert suspected_hotel_ids("H0333", known) == set()
    assert suspected_hotel_ids("X03", known) == {"H03"}  # one substitution away
    assert suspected_hotel_ids("", known) == set()
    assert suspected_hotel_ids("Suisse", known) == set()
    assert suspected_hotel_ids("h07", known) == set()  # no such hotel: warn, block nothing


@pytest.mark.dataset
def test_shipped_workbook_has_no_suspect_hotel_rows(rate_book: RateBook) -> None:
    """The fix must not block any hotel in the supplied workbook."""
    assert all("malformed hotel id" not in reason for reason in rate_book.blocked_hotels.values())
