"""Date understanding (decisions: 'Require explicit dates')."""

from __future__ import annotations

from datetime import date

import pytest

from app.agent.dates import DateKind, describe_date, parse_travel_date

TODAY = date(2026, 11, 19)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("10 January 2027", date(2027, 1, 10)),
        ("10 Jan 2027", date(2027, 1, 10)),
        ("10th January 2027", date(2027, 1, 10)),
        ("January 10, 2027", date(2027, 1, 10)),
        ("Jan 10 2027", date(2027, 1, 10)),
        ("2027-01-10", date(2027, 1, 10)),
        ("15/03/2027", date(2027, 3, 15)),
        ("12 April 2027", date(2027, 4, 12)),
        ("3 May 2027", date(2027, 5, 3)),
        ("05/05/2027", date(2027, 5, 5)),
        ("starting 1 December 2026", date(2026, 12, 1)),
        ("15th of January 2027", date(2027, 1, 15)),
        ("the 3rd of May, 2027", date(2027, 5, 3)),
        ("2027/01/10", date(2027, 1, 10)),
        ("2027.01.10", date(2027, 1, 10)),
        ("15/03/27", date(2027, 3, 15)),
        ("15-03-2027", date(2027, 3, 15)),
    ],
)
def test_exact_dates(text: str, expected: date) -> None:
    result = parse_travel_date(text, today=TODAY)
    assert result.kind is DateKind.EXACT
    assert result.value == expected
    assert result.year_inferred is False


def test_numeric_date_with_two_readings_is_ambiguous() -> None:
    result = parse_travel_date("10/01/2027", today=TODAY)
    assert result.kind is DateKind.AMBIGUOUS
    assert set(result.candidates) == {date(2027, 1, 10), date(2027, 10, 1)}
    assert result.value is None


def test_two_digit_year_keeps_the_ambiguity_rule() -> None:
    result = parse_travel_date("10/01/27", today=TODAY)
    assert result.kind is DateKind.AMBIGUOUS  # asked about, never guessed
    assert set(result.candidates) == {date(2027, 1, 10), date(2027, 10, 1)}


def test_ordinal_of_month_without_a_year() -> None:
    result = parse_travel_date("1st of May", today=TODAY)
    assert (result.kind, result.value, result.year_inferred) == (
        DateKind.EXACT,
        date(2027, 5, 1),
        True,
    )


def test_missing_year_takes_next_occurrence_and_is_flagged() -> None:
    result = parse_travel_date("10 Feb", today=TODAY)
    assert result.kind is DateKind.EXACT
    assert result.value == date(2027, 2, 10)
    assert result.year_inferred is True
    late = parse_travel_date("1 December", today=TODAY)
    assert late.value == date(2026, 12, 1)


@pytest.mark.parametrize("text", ["next Friday", "sometime in spring", "", "soon", "32/01/2027"])
def test_unusable_dates_ask_the_traveller(text: str) -> None:
    assert parse_travel_date(text, today=TODAY).kind is DateKind.NONE


def test_past_dates_are_reported() -> None:
    result = parse_travel_date("1 November 2026", today=TODAY)
    assert result.kind is DateKind.PAST
    assert result.value == date(2026, 11, 1)


def test_dates_are_described_in_words() -> None:
    assert describe_date(date(2027, 1, 10)) == "Sunday 10 January 2027"
