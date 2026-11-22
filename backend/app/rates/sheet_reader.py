"""Typed cell access for the workbook, recording every normalisation or failure."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from openpyxl.worksheet.worksheet import Worksheet

from app.rates.models import Currency, ImportIssue, ImportIssueCode, IssueSeverity
from app.rates.parsing import CellParseError, parse_date_cell, parse_money_cell


class RateImportError(RuntimeError):
    """The workbook is missing something the pricing engine cannot work without."""


class IssueLog:
    def __init__(self) -> None:
        self.items: list[ImportIssue] = []

    def add(self, code: ImportIssueCode, severity: IssueSeverity, location: str, msg: str) -> None:
        self.items.append(ImportIssue(code=code, severity=severity, location=location, message=msg))


def cell_ref(ws: Worksheet, column: int, row: int) -> str:
    return f"{ws.title}!{ws.cell(row=row, column=column).coordinate}"


def header_map(ws: Worksheet, header_row: int) -> dict[str, int]:
    return {
        cell.value.strip().lower(): cell.column
        for cell in ws[header_row]
        if isinstance(cell.value, str)
    }


def find_column(headers: dict[str, int], prefix: str, *, exact: bool = False) -> int:
    for name, col in headers.items():
        if (name == prefix) if exact else name.startswith(prefix):
            return col
    raise RateImportError(f"column {prefix!r} not found in headers {sorted(headers)}")


def data_rows(ws: Worksheet, start: int) -> list[int]:
    return [
        row
        for row in range(start, ws.max_row + 1)
        if any(c.value not in (None, "") for c in ws[row])
    ]


class CellReader:
    def __init__(self, ws: Worksheet, issues: IssueLog) -> None:
        self.ws = ws
        self.issues = issues

    def raw(self, row: int, col: int) -> Any:
        return self.ws.cell(row=row, column=col).value

    def ref(self, row: int, col: int) -> str:
        return cell_ref(self.ws, col, row)

    def money(self, row: int, col: int, *, currency: Currency = Currency.LKR) -> Decimal | None:
        """An amount, or None if blank or unreadable (unreadable is logged as an error)."""
        ref = self.ref(row, col)
        try:
            amount, normalised = parse_money_cell(self.raw(row, col), currency=currency.value)
        except CellParseError as exc:
            self.issues.add(ImportIssueCode.UNPARSEABLE_CELL, IssueSeverity.ERROR, ref, str(exc))
            return None
        if normalised:
            self.issues.add(
                ImportIssueCode.TEXT_MONEY_NORMALISED,
                IssueSeverity.WARNING,
                ref,
                f"amount stored as text {self.raw(row, col)!r}; read as {amount}",
            )
        return amount

    def date(self, row: int, col: int) -> date | None:
        ref = self.ref(row, col)
        try:
            value, normalised = parse_date_cell(self.raw(row, col))
        except CellParseError as exc:
            self.issues.add(ImportIssueCode.UNPARSEABLE_CELL, IssueSeverity.ERROR, ref, str(exc))
            return None
        if normalised:
            self.issues.add(
                ImportIssueCode.TEXT_DATE_NORMALISED,
                IssueSeverity.WARNING,
                ref,
                f"date stored as text {self.raw(row, col)!r}; read as {value.isoformat()}",
            )
        return value
