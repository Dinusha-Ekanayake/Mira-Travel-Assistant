"""Cell-level normalisation of the sales workbook."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest

from app.rates.parsing import (
    CellParseError,
    parse_date_cell,
    parse_hotel_ids,
    parse_money_cell,
    parse_tour_id,
)


class TestParseMoneyCell:
    def test_integer_cell_is_exact(self) -> None:
        assert parse_money_cell(24000) == (Decimal(24000), False)

    def test_float_cell_keeps_decimal_digits_exactly(self) -> None:
        assert parse_money_cell(0.3) == (Decimal("0.3"), False)

    def test_currency_text_is_normalised_and_reported(self) -> None:
        assert parse_money_cell("LKR 28,000") == (Decimal(28000), True)

    @pytest.mark.parametrize("blank", [None, "", "  ", "\u2013", "-"])
    def test_blank_or_dash_is_unavailable_not_zero(self, blank: object) -> None:
        assert parse_money_cell(blank) == (None, False)

    def test_zero_is_a_real_value(self) -> None:
        assert parse_money_cell(0) == (Decimal(0), False)

    @pytest.mark.parametrize("bad", ["call supplier", "LKR", "12,34,5x", True])
    def test_unparseable_value_raises(self, bad: object) -> None:
        with pytest.raises(CellParseError):
            parse_money_cell(bad)

    def test_negative_amount_is_rejected(self) -> None:
        with pytest.raises(CellParseError):
            parse_money_cell(-5)


class TestParseDateCell:
    def test_datetime_cell(self) -> None:
        assert parse_date_cell(datetime(2026, 12, 15)) == (date(2026, 12, 15), False)  # noqa: DTZ001

    def test_text_is_read_as_day_month_year(self) -> None:
        assert parse_date_cell("15/12/2026") == (date(2026, 12, 15), True)

    def test_iso_text_is_accepted(self) -> None:
        assert parse_date_cell("2026-12-15") == (date(2026, 12, 15), True)

    @pytest.mark.parametrize("bad", ["12/15/2026", "soon", None, 45000])
    def test_invalid_or_ambiguous_text_raises(self, bad: object) -> None:
        with pytest.raises(CellParseError):
            parse_date_cell(bad)


class TestIdentifiers:
    @pytest.mark.parametrize(
        ("raw", "expected"), [("T01", "T01"), ("T-13", "T13"), (" t09 ", "T09")]
    )
    def test_tour_ids_are_canonical(self, raw: str, expected: str) -> None:
        assert parse_tour_id(raw) == expected

    @pytest.mark.parametrize("bad", ["", "Tour 1", "H01", None])
    def test_invalid_tour_id_raises(self, bad: object) -> None:
        with pytest.raises(CellParseError):
            parse_tour_id(bad)

    def test_hotel_list_in_order(self) -> None:
        assert parse_hotel_ids("H12, H12, H02") == ("H12", "H12", "H02")

    @pytest.mark.parametrize("blank", ["\u2013", None, ""])
    def test_no_hotels(self, blank: object) -> None:
        assert parse_hotel_ids(blank) == ()

    def test_bad_hotel_id_raises(self) -> None:
        with pytest.raises(CellParseError):
            parse_hotel_ids("H01, Suisse")
