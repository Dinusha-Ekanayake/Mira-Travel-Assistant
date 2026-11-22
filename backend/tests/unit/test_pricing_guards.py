"""Guard rails on synthetic workbooks: bad data must never become a price."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from app.pricing.engine import price_tour
from app.pricing.models import NoPrice, NoPriceReason, Party, QuoteRequest, StaffQuote
from app.rates.loader import RateImportError, load_rate_book
from app.rates.models import ImportIssueCode, RateBook
from tests.support.workbook import (
    HOTEL_ROWS,
    SETTINGS_ROWS,
    TOUR_ROWS,
    TRANSPORT_ROWS,
    D,
    WorkbookSpec,
    build_workbook,
)

TODAY = date(2026, 11, 19)
START = date(2027, 5, 10)


def _book(tmp_path: Path, **spec: Any) -> RateBook:
    return load_rate_book(build_workbook(tmp_path / "rates.xlsx", WorkbookSpec(**spec)))


def _price(book: RateBook, tour: str = "T20", adults: int = 2, ages: tuple[int, ...] = ()) -> Any:
    party = Party(adults=adults, child_ages=ages)
    return price_tour(book, QuoteRequest(tour_id=tour, start_date=START, party=party), today=TODAY)


def _hotel(**changes: Any) -> list[tuple[Any, ...]]:
    names = ["id", "name", "season", "from", "to", "double", "single", "extra", "notes"]
    row = dict(zip(names, HOTEL_ROWS[0], strict=True)) | changes
    return [tuple(row[n] for n in names)]


def _no_price(result: Any, reason: NoPriceReason) -> None:
    assert isinstance(result, NoPrice), result
    assert result.reason is reason
    assert result.staff_flag is True


def test_baseline_synthetic_quote_and_exact_deposit(tmp_path: Path) -> None:
    """LKR 36,000 car + 414,000 room = 450,000 -> USD 1,500 -> /0.75 = 2,000 exactly."""
    quote = _price(_book(tmp_path))
    assert isinstance(quote, StaffQuote)
    assert quote.price_usd == Decimal(2000)
    assert quote.deposit_usd == Decimal(500)  # 25% of an exact figure: no extra dollar


def test_currency_prefix_mismatch_is_not_priced(tmp_path: Path) -> None:
    book = _book(tmp_path, hotels=_hotel(double="USD 120"))
    _no_price(_price(book), NoPriceReason.ROOM_RATE_MISSING)
    assert ImportIssueCode.UNPARSEABLE_CELL in {i.code for i in book.issues}


@pytest.mark.parametrize("note", ["converted from USD", "usd quote withdrawn"])
def test_unclear_currency_note_blocks_hotel(tmp_path: Path, note: str) -> None:
    book = _book(tmp_path, hotels=_hotel(notes=note))
    assert "H01" in book.blocked_hotels
    _no_price(_price(book), NoPriceReason.RATE_INVALID)


def test_usd_contract_note_is_accepted(tmp_path: Path) -> None:
    book = _book(
        tmp_path, hotels=_hotel(double=1380, single=1000, extra=20, notes="USD (contract)")
    )
    quote = _price(book)
    assert isinstance(quote, StaffQuote)
    assert quote.cost_usd_native == Decimal(1380)


@pytest.mark.parametrize("amount", [50, 5_000_000])
def test_implausible_amount_blocks_hotel(tmp_path: Path, amount: int) -> None:
    book = _book(tmp_path, hotels=_hotel(double=amount))
    _no_price(_price(book), NoPriceReason.RATE_INVALID)


def test_zero_room_rate_is_unavailable_not_free(tmp_path: Path) -> None:
    book = _book(tmp_path, hotels=_hotel(double=0))
    _no_price(_price(book), NoPriceReason.ROOM_RATE_MISSING)
    assert ImportIssueCode.ZERO_RATE in {i.code for i in book.issues}


@pytest.mark.parametrize("bad_date", ["03/04/2027", "soon"])
def test_unreadable_hotel_date_blocks_hotel(tmp_path: Path, bad_date: str) -> None:
    rows = [*HOTEL_ROWS, _hotel(**{"from": bad_date, "double": 500000})[0]]
    book = _book(tmp_path, hotels=rows)
    _no_price(_price(book), NoPriceReason.RATE_INVALID)


def test_overlapping_rows_never_price_even_if_equal(tmp_path: Path) -> None:
    rows = [*HOTEL_ROWS, _hotel(**{"from": D(2027, 5, 1), "to": D(2027, 5, 31)})[0]]
    _no_price(_price(_book(tmp_path, hotels=rows)), NoPriceReason.RATE_CONFLICT)


def test_tour_with_inconsistent_days_is_not_rated(tmp_path: Path) -> None:
    tours = [*TOUR_ROWS[:1], ("T20", "Bad", "Multi-day", 3, 1, 0, 0, 0, 0, "H01", None)]
    book = _book(tmp_path, tours=tours)
    _no_price(_price(book), NoPriceReason.TOUR_NOT_RATED)
    assert ImportIssueCode.TOUR_DATA_INCONSISTENT in {i.code for i in book.issues}


def test_duplicate_tour_rows_are_both_dropped(tmp_path: Path) -> None:
    book = _book(tmp_path, tours=[*TOUR_ROWS, TOUR_ROWS[1]])
    _no_price(_price(book), NoPriceReason.TOUR_NOT_RATED)


@pytest.mark.parametrize(
    "bands",
    [
        [("Car", 1, 3, 18000), ("Van", 3, 8, 26000), ("Coach", 9, 20, 45000)],
        [("Car", 1, 3, 18000), ("Coach", 9, 20, 45000)],
        [("Car", 1, 3, 0), ("Van", 4, 8, 26000), ("Coach", 9, 20, 45000)],
        [("Car", 1, 3, 18000), ("Van", 4, 8, 26000)],
        [("Car", 1, None, 18000), ("Van", 4, 8, 26000), ("Coach", 9, 20, 45000)],
    ],
    ids=["overlap", "gap", "zero-rate", "short-of-cap", "blank-max"],
)
def test_bad_vehicle_bands_fail_closed(tmp_path: Path, bands: list[tuple[Any, ...]]) -> None:
    with pytest.raises(RateImportError):
        _book(tmp_path, transport=bands)


@pytest.mark.parametrize(
    "settings",
    [
        [*SETTINGS_ROWS, SETTINGS_ROWS[1]],
        [r if not r[0].startswith("Max") else (r[0], None, None) for r in SETTINGS_ROWS],
        [r if not r[0].startswith("FX") else (r[0], 300, "no date here") for r in SETTINGS_ROWS],
        [r if not r[0].startswith("Margin – day") else (r[0], 1.2, None) for r in SETTINGS_ROWS],
    ],
    ids=["duplicate", "blank-cap", "no-fx-date", "margin-out-of-range"],
)
def test_bad_settings_fail_closed(tmp_path: Path, settings: list[tuple[Any, ...]]) -> None:
    with pytest.raises(RateImportError):
        _book(tmp_path, settings=settings)


def test_fx_validity_with_full_month_name(tmp_path: Path) -> None:
    settings = [
        r if not r[0].startswith("FX") else (r[0], 300, "Fixed for quoting until 30 September 2027")
        for r in SETTINGS_ROWS
    ]
    assert _book(tmp_path, settings=settings).settings.fx_valid_until == date(2027, 9, 30)


def test_one_adult_with_child_gets_single_and_extra_bed(tmp_path: Path) -> None:
    quote = _price(_book(tmp_path), adults=1, ages=(6,))
    assert isinstance(quote, StaffQuote)
    rooms = {line.code for line in quote.line_items if line.code.startswith("room_")}
    assert rooms == {"room_single", "room_extra_bed"}


@pytest.mark.parametrize(
    ("age", "kind"), [(1, "infant"), (2, "child"), (11, "child"), (12, "adult")]
)
def test_age_boundaries(tmp_path: Path, age: int, kind: str) -> None:
    quote = _price(_book(tmp_path), tour="T01", adults=1, ages=(age,))
    assert isinstance(quote, StaffQuote)
    codes = {line.code: line.quantity for line in quote.line_items}
    assert codes["entrance_adult"] == (2 if kind == "adult" else 1)
    assert ("entrance_child" in codes) is (kind == "child")


def test_rated_cap_distinct_from_headcount_cap(tmp_path: Path) -> None:
    settings = [r if not r[0].startswith("Max") else (r[0], 8, None) for r in SETTINGS_ROWS]
    transport = [r for r in TRANSPORT_ROWS if r[0] != "Mini coach"]
    book = _book(tmp_path, settings=settings, transport=transport)
    _no_price(_price(book, tour="T01", adults=9), NoPriceReason.GROUP_TOO_LARGE)
    assert isinstance(_price(book, tour="T01", adults=8, ages=(0,)), StaffQuote)


def test_no_price_traveller_view_hides_internal_detail(tmp_path: Path) -> None:
    result = _price(_book(tmp_path, hotels=_hotel(notes="converted from USD")))
    assert isinstance(result, NoPrice)
    public = result.traveller_view().model_dump()
    assert set(public) == {"tour_id", "message", "specialist_follow_up"}
    assert "Hotels!" not in str(public)
    assert "H01" not in str(public)
