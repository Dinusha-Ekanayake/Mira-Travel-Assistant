"""Load the sales costing workbook into an immutable ``RateBook``.

The workbook is opened read-only and never written. Global tables (Settings, Seasons,
Transport) fail closed: if they cannot be trusted, nothing is priced. Row-level problems
in Tours and Hotels make only the affected trips go to a specialist.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from openpyxl.worksheet.worksheet import Worksheet
from pydantic import ValidationError

from app.rates.models import (
    ImportIssueCode,
    IssueSeverity,
    RateBook,
    RateSettings,
    Season,
    VehicleBand,
)
from app.rates.parsing import CellParseError, clean_text, parse_int_cell
from app.rates.product_sheets import read_hotels, read_tours
from app.rates.sheet_reader import CellReader, IssueLog, RateImportError, cell_ref, data_rows
from app.rates.validation import validate_rate_book

__all__ = ["RateImportError", "load_rate_book"]

REQUIRED_SHEETS = ("Settings", "Seasons", "Tours", "Hotels", "Transport")
_FX_UNTIL = re.compile(r"until\s+(\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})", re.IGNORECASE)

_SETTING_KEYS: list[tuple[Callable[[str], bool], str]] = [
    (lambda s: s.startswith("fx rate"), "fx_lkr_per_usd"),
    (lambda s: "margin" in s and "multi-day" in s, "multi_day_tour_margin"),
    (lambda s: "margin" in s and "day tour" in s, "day_tour_margin"),
    (lambda s: s.startswith("deposit"), "multi_day_deposit_rate"),
    (lambda s: s.startswith("full payment"), "full_payment_window_days"),
    (lambda s: s.startswith("max group"), "max_group_size"),
    (lambda s: s.startswith("round"), "rounding_step_usd"),
]
_INT_SETTINGS = {"full_payment_window_days", "max_group_size"}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _parse_fx_until(note: str) -> date | None:
    if not (m := _FX_UNTIL.search(note)):
        return None
    for fmt in ("%d %b %Y", "%d %B %Y"):
        try:
            return datetime.strptime(m.group(1), fmt).date()  # noqa: DTZ007 - a calendar date
        except ValueError:
            continue
    return None


def _read_settings(ws: Worksheet, issues: IssueLog) -> RateSettings:
    reader = CellReader(ws, issues)
    values: dict[str, Any] = {}
    provenance: dict[str, str] = {}
    fx_valid_until: date | None = None
    for row in data_rows(ws, 2):
        label = str(reader.raw(row, 1) or "").strip().lower().replace("\u2013", "-")
        key = next((k for match, k in _SETTING_KEYS if match(label)), None)
        if key is None:
            issues.add(
                ImportIssueCode.UNKNOWN_SETTING,
                IssueSeverity.WARNING,
                cell_ref(ws, 1, row),
                f"unrecognised setting {reader.raw(row, 1)!r}",
            )
            continue
        if key in values:
            raise RateImportError(f"setting {key} appears twice (second at Settings!{row})")
        try:
            values[key] = (
                parse_int_cell(reader.raw(row, 2)) if key in _INT_SETTINGS else reader.money(row, 2)
            )
        except CellParseError as exc:
            raise RateImportError(f"setting {key} at {cell_ref(ws, 2, row)}: {exc}") from exc
        provenance[key] = cell_ref(ws, 2, row)
        if key == "fx_lkr_per_usd":
            fx_valid_until = _parse_fx_until(clean_text(reader.raw(row, 3)) or "")
            provenance["fx_valid_until"] = cell_ref(ws, 3, row)
    missing = [k for _, k in _SETTING_KEYS if values.get(k) is None]
    if missing or fx_valid_until is None:
        raise RateImportError(f"Settings tab is missing {missing or ['FX validity date']}")
    try:
        return RateSettings(**values, fx_valid_until=fx_valid_until, provenance=provenance)
    except ValidationError as exc:
        raise RateImportError(f"Settings values out of range: {exc}") from exc


def _read_seasons(ws: Worksheet, issues: IssueLog) -> tuple[Season, ...]:
    reader = CellReader(ws, issues)
    seasons = []
    for row in data_rows(ws, 2):
        start, end = reader.date(row, 2), reader.date(row, 3)
        if start is None or end is None or start > end:
            raise RateImportError(f"Seasons row {row} has unusable dates")
        seasons.append(
            Season(
                name=str(reader.raw(row, 1)).strip(),
                start=start,
                end=end,
                source=f"{ws.title}!{row}",
            )
        )
    if not seasons:
        raise RateImportError("Seasons tab has no usable rows")
    return tuple(sorted(seasons, key=lambda s: s.start))


def _read_vehicles(ws: Worksheet, issues: IssueLog, max_group: int) -> tuple[VehicleBand, ...]:
    reader = CellReader(ws, issues)
    bands = []
    for row in data_rows(ws, 2):
        try:
            bands.append(
                VehicleBand(
                    name=str(reader.raw(row, 1)).strip(),
                    min_travellers=parse_int_cell(reader.raw(row, 2)),
                    max_travellers=parse_int_cell(reader.raw(row, 3)),
                    per_day_lkr=reader.money(row, 4),
                    source=cell_ref(ws, 4, row),
                )
            )
        except (CellParseError, ValidationError) as exc:
            raise RateImportError(f"Transport row {row} is unusable: {exc}") from exc
    bands.sort(key=lambda b: b.min_travellers)
    expected_min = 1
    for band in bands:
        if band.min_travellers != expected_min or band.max_travellers < band.min_travellers:
            raise RateImportError(f"vehicle bands overlap or leave a gap at {band.source}")
        expected_min = band.max_travellers + 1
    if expected_min <= max_group:
        raise RateImportError(f"vehicle bands stop at {expected_min - 1} travellers")
    return tuple(bands)


def load_rate_book(path: Path) -> RateBook:
    """Read the workbook (never written) and return a validated ``RateBook``."""
    if not path.is_file():
        raise RateImportError(f"rate workbook not found: {path}")
    workbook = load_workbook(path, data_only=True, read_only=False)
    try:
        missing = [s for s in REQUIRED_SHEETS if s not in workbook.sheetnames]
        if missing:
            raise RateImportError(f"workbook is missing sheets {missing}")
        issues = IssueLog()
        settings = _read_settings(workbook["Settings"], issues)
        hotels, blocked = read_hotels(workbook["Hotels"], issues)
        book = RateBook(
            settings=settings,
            seasons=_read_seasons(workbook["Seasons"], issues),
            tours=read_tours(workbook["Tours"], issues),
            hotels=hotels,
            blocked_hotels=blocked,
            vehicles=_read_vehicles(workbook["Transport"], issues, settings.max_group_size),
            issues=(),
            source_sha256=_sha256(path),
        )
    finally:
        workbook.close()
    return book.model_copy(update={"issues": (*issues.items, *validate_rate_book(book))})
