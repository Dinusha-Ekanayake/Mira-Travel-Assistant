"""Normalised, immutable view of the sales costing workbook.

Every value keeps a pointer to the workbook cell it came from (e.g. ``Hotels!F12``),
so a staff member can trace any price back to the source sheet.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Currency(StrEnum):
    LKR = "LKR"
    USD = "USD"


class TourType(StrEnum):
    DAY_TOUR = "Day tour"
    MULTI_DAY = "Multi-day"


class IssueSeverity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class ImportIssueCode(StrEnum):
    TEXT_MONEY_NORMALISED = "text_money_normalised"
    TEXT_DATE_NORMALISED = "text_date_normalised"
    TOUR_ID_NORMALISED = "tour_id_normalised"
    USD_CONTRACT_RATE = "usd_contract_rate"
    BLANK_RATE = "blank_rate"
    UNPARSEABLE_CELL = "unparseable_cell"
    HOTEL_RATE_OVERLAP = "hotel_rate_overlap"
    HOTEL_SEASON_MISMATCH = "hotel_season_mismatch"
    UNKNOWN_HOTEL = "unknown_hotel"
    TOUR_HOTEL_COUNT_MISMATCH = "tour_hotel_count_mismatch"
    UNKNOWN_SETTING = "unknown_setting"
    SOURCE_NOTE = "source_note"
    DUPLICATE_ROW = "duplicate_row"
    TOUR_DATA_INCONSISTENT = "tour_data_inconsistent"
    ZERO_RATE = "zero_rate"
    HOTEL_BLOCKED = "hotel_blocked"
    TOUR_NOT_LAUNCHED = "tour_not_launched"


# A costing note such as "New version – not launched yet": the row is a sales draft, so
# it must not produce a price even if the tour page is published by mistake.
_NOT_LAUNCHED = re.compile(r"\b(?:not\s+(?:yet\s+)?launched|unlaunched|pre-?launch)\b", re.I)


class ImportIssue(_Frozen):
    code: ImportIssueCode
    severity: IssueSeverity
    location: str
    message: str


class RateSettings(_Frozen):
    fx_lkr_per_usd: Decimal = Field(gt=0)
    fx_valid_until: date
    day_tour_margin: Decimal = Field(ge=0, lt=1)
    multi_day_tour_margin: Decimal = Field(ge=0, lt=1)
    multi_day_deposit_rate: Decimal = Field(ge=0, le=1)
    full_payment_window_days: int = Field(ge=0)
    max_group_size: int = Field(gt=0)
    rounding_step_usd: Decimal = Field(gt=0)
    provenance: dict[str, str]
    # Keys changed by a demo override; empty for the workbook baseline.
    overridden: tuple[str, ...] = ()


class Season(_Frozen):
    name: str
    start: date
    end: date
    source: str


class TourRate(_Frozen):
    tour_id: str
    name: str
    type: TourType
    days: int = Field(gt=0)
    nights: int = Field(ge=0)
    guide_per_day: Decimal = Field(ge=0)
    entrance_adult: Decimal = Field(ge=0)
    entrance_child: Decimal = Field(ge=0)
    meals_per_adult_per_day: Decimal = Field(ge=0)
    hotel_ids: tuple[str, ...]
    notes: str | None = None
    provenance: dict[str, str]

    @property
    def not_launched(self) -> bool:
        """The workbook note marks this costing row as not launched yet."""
        return bool(self.notes and _NOT_LAUNCHED.search(self.notes))


class HotelRate(_Frozen):
    hotel_id: str
    name: str
    season: str
    valid_from: date
    valid_to: date
    currency: Currency
    # None means unavailable. A room rate is never zero.
    double: Decimal | None = Field(default=None, gt=0)
    single: Decimal | None = Field(default=None, gt=0)
    extra_bed: Decimal | None = Field(default=None, gt=0)
    notes: str | None = None
    row: int
    provenance: dict[str, str]

    def covers(self, night: date) -> bool:
        return self.valid_from <= night <= self.valid_to


class VehicleBand(_Frozen):
    name: str
    min_travellers: int = Field(gt=0)
    max_travellers: int = Field(gt=0)
    per_day_lkr: Decimal = Field(gt=0)
    source: str


class RateBook(_Frozen):
    settings: RateSettings
    seasons: tuple[Season, ...]
    tours: dict[str, TourRate]
    hotels: tuple[HotelRate, ...]
    # Hotels with a row the importer could not trust; every night there goes to staff.
    blocked_hotels: dict[str, str] = Field(default_factory=dict)
    vehicles: tuple[VehicleBand, ...]
    issues: tuple[ImportIssue, ...]
    source_sha256: str

    @property
    def rate_period(self) -> tuple[date, date]:
        """First and last dates covered by the Seasons tab."""
        return min(s.start for s in self.seasons), max(s.end for s in self.seasons)

    def hotel_rows_covering(self, hotel_id: str, night: date) -> list[HotelRate]:
        return [r for r in self.hotels if r.hotel_id == hotel_id and r.covers(night)]

    def has_hotel(self, hotel_id: str) -> bool:
        return any(r.hotel_id == hotel_id for r in self.hotels)

    def vehicle_for(self, travellers: int) -> VehicleBand | None:
        return next(
            (v for v in self.vehicles if v.min_travellers <= travellers <= v.max_travellers),
            None,
        )
