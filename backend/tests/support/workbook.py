"""Build small synthetic rate workbooks to exercise importer and engine guard rails."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from openpyxl import Workbook

D = datetime  # workbook cells hold datetimes

SETTINGS_ROWS: list[tuple[str, Any, str | None]] = [
    ("FX rate (LKR per 1 USD)", 300, "Fixed for quoting until 31 Oct 2027"),
    ("Margin – day tours", 0.3, None),
    ("Margin – multi-day tours", 0.25, None),
    ("Deposit – multi-day tours", 0.25, None),
    ("Full payment if starting within (days)", 30, None),
    ("Max group size", 20, None),
    ("Round booking total up to next (USD)", 5, None),
]
TRANSPORT_ROWS: list[tuple[str, Any, Any, Any]] = [
    ("Car", 1, 3, 18000),
    ("Van", 4, 8, 26000),
    ("Mini coach", 9, 20, 45000),
]
SEASON_ROWS = [("Year", D(2026, 11, 1), D(2027, 10, 31))]
# id, name, type, days, nights, guide, entrance adult, entrance child, meals, hotels, notes
TOUR_ROWS: list[tuple[Any, ...]] = [
    ("T01", "Day tour", "Day tour", 1, 0, 9000, 16500, 8250, 3000, "–", None),
    ("T20", "Two days", "Multi-day", 2, 1, 0, 0, 0, 0, "H01", None),
]
# id, name, season, from, to, double, single, extra bed, notes
HOTEL_ROWS: list[tuple[Any, ...]] = [
    ("H01", "Test Hotel", "Year", D(2026, 11, 1), D(2027, 10, 31), 414000, 300000, 5000, None),
]


@dataclass
class WorkbookSpec:
    settings: Sequence[tuple[str, Any, str | None]] = field(default_factory=lambda: SETTINGS_ROWS)
    seasons: Sequence[tuple[Any, ...]] = field(default_factory=lambda: SEASON_ROWS)
    tours: Sequence[tuple[Any, ...]] = field(default_factory=lambda: TOUR_ROWS)
    hotels: Sequence[tuple[Any, ...]] = field(default_factory=lambda: HOTEL_ROWS)
    transport: Sequence[tuple[Any, ...]] = field(default_factory=lambda: TRANSPORT_ROWS)


def build_workbook(path: Path, spec: WorkbookSpec | None = None) -> Path:
    spec = spec or WorkbookSpec()
    wb = Workbook()
    readme = wb.active
    assert readme is not None
    readme.title = "READ ME"
    readme["A1"] = "Synthetic test workbook"

    ws = wb.create_sheet("Settings")
    ws.append(["Setting", "Value", "Notes"])
    for row in spec.settings:
        ws.append(list(row))

    ws = wb.create_sheet("Seasons")
    ws.append(["Season", "From", "To"])
    for row in spec.seasons:
        ws.append(list(row))

    ws = wb.create_sheet("Tours")
    ws.append(
        [
            "Tour ID",
            "Tour",
            "Type",
            "Days",
            "Nights",
            "Guide (LKR per day, per group)",
            "Entrance adult (LKR, whole tour)",
            "Entrance child 2–11 (LKR, whole tour)",
            "Meals (LKR per adult per day)",
            "Hotels by night (in order)",
            "Notes",
        ]
    )
    for row in spec.tours:
        ws.append(list(row))

    ws = wb.create_sheet("Hotels")
    ws.append(["Hotel contract rates – LKR per ROOM per night."])
    ws.append([])
    ws.append(
        [
            "Hotel ID",
            "Hotel",
            "Season",
            "Valid from",
            "Valid to",
            "Double room (LKR)",
            "Single room (LKR)",
            "Extra bed – child (LKR)",
            "Notes",
        ]
    )
    for row in spec.hotels:
        ws.append(list(row))

    ws = wb.create_sheet("Transport")
    ws.append(["Vehicle", "Min travellers", "Max travellers", "LKR per day (incl. driver, fuel)"])
    for row in spec.transport:
        ws.append(list(row))

    wb.save(path)
    return path
