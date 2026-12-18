"""Deterministic interpretation of the date phrase the router copies from the traveller.

The model never decides the date: it only quotes the phrase. Ambiguous numeric dates
(both parts 12 or less, e.g. 10/01/2027) return both readings so Mira can ask, and
pricing waits for a confirmed ISO date (decisions: "Require explicit dates").
Day-first is the default reading when only one is a valid date; a two-digit year is
read as 20xx. Year-first numeric dates are always year, month, day.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from enum import StrEnum

_MONTHS = {
    name: index
    for index, names in enumerate(
        [
            ("jan", "january"),
            ("feb", "february"),
            ("mar", "march"),
            ("apr", "april"),
            ("may",),
            ("jun", "june"),
            ("jul", "july"),
            ("aug", "august"),
            ("sep", "sept", "september"),
            ("oct", "october"),
            ("nov", "november"),
            ("dec", "december"),
        ],
        start=1,
    )
    for name in names
}
_MONTH = (
    r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
_DAY = r"(\d{1,2})(?:st|nd|rd|th)?"
_YEAR = r"(\d{4})"
_DAY_MONTH_YEAR = re.compile(rf"\b{_DAY}\s+(?:of\s+)?{_MONTH}\.?(?:,?\s+{_YEAR})?\b", re.IGNORECASE)
_MONTH_DAY_YEAR = re.compile(
    rf"\b{_MONTH}\.?\s+(?:the\s+)?{_DAY}(?:,?\s+{_YEAR})?\b", re.IGNORECASE
)
# Year first ("2027-01-10", "2027/01/10", "2027.01.10") is always year, month, day.
_ISO = re.compile(r"\b(\d{4})([-/.])(\d{1,2})\2(\d{1,2})\b")
# Day or month first, with a four- or two-digit year ("10/01/2027", "10/01/27").
_NUMERIC = re.compile(r"\b(\d{1,2})([/.-])(\d{1,2})\2(\d{4}|\d{2})\b")


class DateKind(StrEnum):
    EXACT = "exact"
    AMBIGUOUS = "ambiguous"
    PAST = "past"
    NONE = "none"


@dataclass(frozen=True)
class DateParse:
    kind: DateKind
    value: date | None = None
    candidates: tuple[date, ...] = ()
    year_inferred: bool = False


def _safe(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _finish(value: date | None, today: date, *, inferred: bool = False) -> DateParse:
    if value is None:
        return DateParse(DateKind.NONE)
    if value < today:
        return DateParse(DateKind.PAST, value=value)
    return DateParse(DateKind.EXACT, value=value, year_inferred=inferred)


def _named_month(day: str, month: str, year: str | None, today: date) -> DateParse:
    month_no = _MONTHS[month.lower().rstrip(".")]
    if year:
        return _finish(_safe(int(year), month_no, int(day)), today)
    this_year = _safe(today.year, month_no, int(day))
    if this_year is None:
        return DateParse(DateKind.NONE)
    value = this_year if this_year >= today else _safe(today.year + 1, month_no, int(day))
    return _finish(value, today, inferred=True)


def parse_travel_date(text: str, *, today: date) -> DateParse:
    """Interpret one date phrase. Relative phrases ("next Friday") are not guessed."""
    text = text.strip()
    if not text:
        return DateParse(DateKind.NONE)
    if m := _ISO.search(text):
        return _finish(_safe(int(m.group(1)), int(m.group(3)), int(m.group(4))), today)
    if m := _NUMERIC.search(text):
        first, second = int(m.group(1)), int(m.group(3))
        year = int(m.group(4)) + (2000 if len(m.group(4)) == 2 else 0)
        day_first = _safe(year, second, first)
        month_first = _safe(year, first, second)
        if day_first and month_first and day_first != month_first:
            future = tuple(d for d in (day_first, month_first) if d >= today)
            if len(future) == 2:
                return DateParse(DateKind.AMBIGUOUS, candidates=future)
            return _finish(future[0] if future else day_first, today)
        return _finish(day_first or month_first, today)
    if m := _DAY_MONTH_YEAR.search(text):
        return _named_month(m.group(1), m.group(2), m.group(3), today)
    if m := _MONTH_DAY_YEAR.search(text):
        return _named_month(m.group(2), m.group(1), m.group(3), today)
    return DateParse(DateKind.NONE)


def describe_date(value: date) -> str:
    """A date in words, as Mira repeats it back (for example 'Sunday 10 January 2027')."""
    return f"{value:%A} {value.day} {value:%B %Y}"
