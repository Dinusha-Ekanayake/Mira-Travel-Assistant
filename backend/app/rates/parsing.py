"""Strict cell parsers. They normalise known messy formats and refuse anything else.

Each parser returns ``(value, was_normalised)`` so the importer can report every cell
it had to reinterpret.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

_BLANKS = {"", "-", "\u2013", "\u2014"}  # hyphen, en dash, em dash
_MONEY_TEXT = re.compile(
    r"^(LKR|USD|Rs\.?)?\s*([0-9]{1,3}(?:,[0-9]{3})*|[0-9]+)(?:\.([0-9]+))?$", re.IGNORECASE
)
_PREFIX_CURRENCY = {"lkr": "LKR", "rs": "LKR", "rs.": "LKR", "usd": "USD"}
_DMY = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")
_ISO = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_TOUR_ID = re.compile(r"^T-?(\d{1,3})$", re.IGNORECASE)
_HOTEL_ID = re.compile(r"^H\d{2}$")


class CellParseError(ValueError):
    """A cell holds a value the importer must not guess about."""


def _is_blank(value: object) -> bool:
    return value is None or (isinstance(value, str) and value.strip() in _BLANKS)


def parse_money_cell(value: object, *, currency: str = "LKR") -> tuple[Decimal | None, bool]:
    """Parse a non-negative amount in ``currency``. Blank means *unavailable*, never zero.

    A text prefix naming a different currency (e.g. ``"USD 120"`` in an LKR column) is
    refused rather than silently converted.
    """
    if _is_blank(value):
        return None, False
    if isinstance(value, bool):
        raise CellParseError(f"boolean is not an amount: {value!r}")
    if isinstance(value, int | float):
        amount = Decimal(str(value))
        normalised = False
    elif isinstance(value, str):
        match = _MONEY_TEXT.match(value.strip())
        if not match:
            raise CellParseError(f"not an amount: {value!r}")
        prefix = (match.group(1) or "").lower()
        if prefix and _PREFIX_CURRENCY[prefix] != currency:
            raise CellParseError(f"{value!r} is not in {currency}")
        whole = match.group(2).replace(",", "")
        amount = Decimal(f"{whole}.{match.group(3)}" if match.group(3) else whole)
        normalised = True
    else:
        raise CellParseError(f"unsupported cell type {type(value).__name__}")
    if not amount.is_finite() or amount < 0:
        raise CellParseError(f"amount must be finite and non-negative: {value!r}")
    return amount, normalised


def parse_date_cell(value: object) -> tuple[date, bool]:
    """Parse a date. Text is ISO or day/month/year; ambiguous text dates are refused."""
    if isinstance(value, datetime):
        return value.date(), False
    if isinstance(value, date):
        return value, False
    if isinstance(value, str):
        text = value.strip()
        try:
            if m := _DMY.match(text):
                day, month = int(m.group(1)), int(m.group(2))
                if day <= 12 and month <= 12 and day != month:
                    raise CellParseError(f"ambiguous date {value!r}: day and month both <= 12")
                return date(int(m.group(3)), month, day), True
            if m := _ISO.match(text):
                return date(int(m.group(1)), int(m.group(2)), int(m.group(3))), True
        except ValueError as exc:
            raise CellParseError(f"invalid date {value!r}: {exc}") from exc
    raise CellParseError(f"not a date: {value!r}")


def parse_int_cell(value: object) -> int:
    if isinstance(value, bool) or _is_blank(value):
        raise CellParseError(f"not an integer: {value!r}")
    try:
        number = Decimal(str(value).strip())
    except InvalidOperation as exc:
        raise CellParseError(f"not an integer: {value!r}") from exc
    if number != number.to_integral_value():
        raise CellParseError(f"not a whole number: {value!r}")
    return int(number)


def parse_tour_id(value: object) -> str:
    """Canonical tour id: ``T-13`` and ``t13`` both become ``T13``."""
    if not isinstance(value, str) or not (m := _TOUR_ID.match(value.strip())):
        raise CellParseError(f"not a tour id: {value!r}")
    return f"T{int(m.group(1)):02d}"


def parse_hotel_ids(value: object) -> tuple[str, ...]:
    if _is_blank(value):
        return ()
    if not isinstance(value, str):
        raise CellParseError(f"not a hotel list: {value!r}")
    ids = tuple(part.strip() for part in value.split(","))
    bad = [i for i in ids if not _HOTEL_ID.match(i)]
    if bad:
        raise CellParseError(f"invalid hotel ids {bad} in {value!r}")
    return ids


def clean_text(value: object) -> str | None:
    if _is_blank(value):
        return None
    return str(value).strip()
