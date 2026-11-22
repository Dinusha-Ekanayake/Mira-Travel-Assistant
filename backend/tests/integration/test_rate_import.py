"""Import of the real 2026/27 workbook, including its known data problems."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.rates.models import Currency, ImportIssueCode, RateBook, TourType

pytestmark = pytest.mark.dataset


def _issues(book: RateBook, code: ImportIssueCode) -> list[str]:
    return [i.location for i in book.issues if i.code == code]


def test_settings_match_the_workbook(rate_book: RateBook) -> None:
    s = rate_book.settings
    assert s.fx_lkr_per_usd == Decimal(300)
    assert s.fx_valid_until == date(2027, 10, 31)
    assert s.day_tour_margin == Decimal("0.3")
    assert s.multi_day_tour_margin == Decimal("0.25")
    assert s.multi_day_deposit_rate == Decimal("0.25")
    assert s.full_payment_window_days == 30
    assert s.max_group_size == 20
    assert s.rounding_step_usd == Decimal(5)
    assert s.provenance["fx_lkr_per_usd"] == "Settings!B2"


def test_seasons_cover_the_rate_year(rate_book: RateBook) -> None:
    assert len(rate_book.seasons) == 4
    assert rate_book.rate_period == (date(2026, 11, 1), date(2027, 10, 31))


def test_tours_are_normalised(rate_book: RateBook) -> None:
    tours = rate_book.tours
    assert "T13" in tours
    assert "T-13" not in tours
    assert "T10" not in tours
    assert "T16" not in tours
    assert tours["T01"].type is TourType.DAY_TOUR
    assert tours["T01"].hotel_ids == ()
    assert tours["T09"].hotel_ids == ("H12", "H12", "H02", "H02", "H03", "H03")
    assert tours["T09"].provenance["guide_per_day"] == "Tours!F10"
    assert ImportIssueCode.TOUR_ID_NORMALISED in {i.code for i in rate_book.issues}


def test_text_money_and_dates_are_normalised(rate_book: RateBook) -> None:
    h02 = [r for r in rate_book.hotels if r.hotel_id == "H02" and r.season == "Shoulder"]
    assert {r.double for r in h02} == {Decimal(28000)}
    assert "Hotels!F8" in _issues(rate_book, ImportIssueCode.TEXT_MONEY_NORMALISED)
    h08_peak = next(r for r in rate_book.hotels if r.hotel_id == "H08" and r.season == "Peak")
    assert h08_peak.valid_from == date(2026, 12, 15)
    assert "Hotels!D33" in _issues(rate_book, ImportIssueCode.TEXT_DATE_NORMALISED)


def test_usd_contract_and_blank_rates(rate_book: RateBook) -> None:
    yala = [r for r in rate_book.hotels if r.hotel_id == "H10"]
    assert yala
    assert all(r.currency is Currency.USD for r in yala)
    tea_factory = [r for r in rate_book.hotels if r.hotel_id == "H04"]
    assert tea_factory
    assert all(r.single is None for r in tea_factory)
    assert all(r.currency is Currency.LKR for r in tea_factory)


def test_known_anomalies_are_reported(rate_book: RateBook) -> None:
    overlaps = _issues(rate_book, ImportIssueCode.HOTEL_RATE_OVERLAP)
    assert any("13" in loc and "56" in loc for loc in overlaps)
    mismatches = _issues(rate_book, ImportIssueCode.HOTEL_SEASON_MISMATCH)
    for row in ("Hotels!29", "Hotels!30", "Hotels!31", "Hotels!56"):
        assert row in mismatches


def test_vehicle_bands(rate_book: RateBook) -> None:
    bands = [
        (v.name, v.min_travellers, v.max_travellers, v.per_day_lkr) for v in rate_book.vehicles
    ]
    assert bands == [
        ("Car", 1, 3, Decimal(18000)),
        ("Van", 4, 8, Decimal(26000)),
        ("Mini coach", 9, 20, Decimal(45000)),
    ]


def test_source_hash_is_recorded(rate_book: RateBook) -> None:
    assert len(rate_book.source_sha256) == 64
