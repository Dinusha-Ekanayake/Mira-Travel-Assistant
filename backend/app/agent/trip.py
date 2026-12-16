"""What Mira knows about the trip, how each turn updates it, and what to ask next (R1).

The router (a model) only extracts candidate facts. This module decides how they merge:
confirmed facts from earlier turns are kept, a bare traveller count is the new total
("add" adds), dates are interpreted by code, and trip and traveller types are derived
deterministically when the conversation implies them.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.agent.dates import DateKind, parse_travel_date

# Policy P01: private tours are for 1 to 20 travellers (infants count). Larger parties go
# straight to a specialist; the pricing engine applies the same cap.
MAX_TRAVELLERS = 20
MAX_CHILD_AGES = 50  # matches the pricing request's Party.child_ages limit

TripType = Literal["day_tour", "multi_day", "custom"]
TravellerType = Literal["solo", "couple", "family", "group"]


class MissingField(StrEnum):
    TOUR = "tour"
    PARTY = "party"
    CHILD_AGES = "child_ages"
    DATE = "date"
    CONFIRM_DATE = "confirm_date"


class TripDetails(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    tour_id: str | None = None
    trip_type: TripType | None = None
    traveller_type: TravellerType | None = None
    traveller_type_explicit: bool = False
    adults: int | None = Field(default=None, ge=0, le=100)
    # None = not yet known; () = no children. Ages 0-17: adults are counted in ``adults``.
    child_ages: tuple[int, ...] | None = Field(default=None, max_length=MAX_CHILD_AGES)
    children_without_ages: int = Field(default=0, ge=0, le=50)
    start_date: date | None = None
    date_candidates: tuple[date, ...] = ()
    date_in_past: bool = False
    year_inferred: bool = False
    destinations: tuple[str, ...] = ()
    duration_days: int | None = Field(default=None, ge=1, le=60)


class TripUpdate(BaseModel):
    """Facts extracted from one traveller turn, already validated."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    tour_id: str | None = None
    trip_type: TripType | None = None
    traveller_type: TravellerType | None = None
    adults: int | None = Field(default=None, ge=0, le=100)
    adults_change: Literal["set", "add"] | None = None
    child_ages: tuple[int, ...] | None = Field(default=None, max_length=MAX_CHILD_AGES)
    children_without_ages: int | None = Field(default=None, ge=0, le=50)
    date_text: str | None = None
    destinations: tuple[str, ...] = ()
    duration_days: int | None = Field(default=None, ge=1, le=60)


def _derive_traveller_type(
    adults: int | None, ages: tuple[int, ...] | None
) -> TravellerType | None:
    if adults is None:
        return None
    if ages:
        return "family"
    if ages is None:
        return None
    if adults == 1:
        return "solo"
    return "couple" if adults == 2 else "group"


def _trip_type_for(category: str | None) -> TripType | None:
    if category is None:
        return None
    return "day_tour" if category.strip().lower() in {"day tour", "city tour"} else "multi_day"


def merge_trip(
    trip: TripDetails,
    update: TripUpdate,
    *,
    today: date,
    tour_category: Callable[[str], str | None],
) -> TripDetails:
    """Return a new TripDetails with this turn's facts merged in (never mutates)."""
    changes: dict[str, object] = {}

    if update.adults is not None:
        add = update.adults_change == "add" and trip.adults is not None
        changes["adults"] = trip.adults + update.adults if add and trip.adults else update.adults
    if update.child_ages is not None:
        changes["child_ages"] = tuple(update.child_ages)
        changes["children_without_ages"] = 0
    elif update.children_without_ages:
        changes["children_without_ages"] = update.children_without_ages
    elif update.adults is not None and trip.child_ages is None and not trip.children_without_ages:
        # "for 2 adults" with no children mentioned is a complete party (live S02 finding).
        # Children mentioned in a later turn still replace this.
        changes["child_ages"] = ()

    if update.tour_id is not None:
        changes["tour_id"] = update.tour_id
        derived = _trip_type_for(tour_category(update.tour_id))
        if derived is not None:
            changes["trip_type"] = derived
    elif update.trip_type is not None:
        changes["trip_type"] = update.trip_type

    if update.destinations:
        changes["destinations"] = tuple(update.destinations)
    if update.duration_days is not None:
        changes["duration_days"] = update.duration_days

    if update.date_text:
        parsed = parse_travel_date(update.date_text, today=today)
        if parsed.kind is DateKind.EXACT:
            changes.update(
                start_date=parsed.value,
                date_candidates=(),
                date_in_past=False,
                year_inferred=parsed.year_inferred,
            )
        elif parsed.kind is DateKind.AMBIGUOUS:
            changes.update(start_date=None, date_candidates=parsed.candidates, date_in_past=False)
        elif parsed.kind is DateKind.PAST:
            changes.update(start_date=None, date_candidates=(), date_in_past=True)

    if update.traveller_type is not None:
        changes.update(traveller_type=update.traveller_type, traveller_type_explicit=True)
    elif not trip.traveller_type_explicit:
        adults = changes.get("adults", trip.adults)
        ages = changes.get("child_ages", trip.child_ages)
        changes["traveller_type"] = _derive_traveller_type(
            adults if isinstance(adults, int) else None,
            ages if isinstance(ages, tuple) else None,
        )
    try:
        # Validated, not ``model_copy``: an out-of-range update (say 150 adults added to
        # 90) is dropped instead of producing a trip no card or quote can hold.
        return TripDetails.model_validate({**trip.model_dump(), **changes})
    except ValidationError:
        return trip


def headcount(trip: TripDetails) -> int:
    """Everyone travelling, infants included (the P01 cap counts every person)."""
    return (trip.adults or 0) + len(trip.child_ages or ()) + trip.children_without_ages


def party_too_large(trip: TripDetails) -> bool:
    return headcount(trip) > MAX_TRAVELLERS


def trip_fingerprint(trip: TripDetails) -> str:
    """What a price depends on (tour, party, dates): equal fingerprints, equal quote."""
    ages = ",".join(str(a) for a in sorted(trip.child_ages or ()))
    when = trip.start_date.isoformat() if trip.start_date else "-"
    return (
        f"{trip.tour_id or '-'}|{trip.adults if trip.adults is not None else '-'}|{ages}"
        f"|{trip.children_without_ages}|{when}"
    )


def next_missing(trip: TripDetails) -> MissingField | None:
    """The single most useful thing still needed before a quote, or None if ready."""
    if trip.tour_id is None:
        return MissingField.TOUR
    if trip.adults is None or (trip.child_ages is None and not trip.children_without_ages):
        return MissingField.PARTY
    if trip.children_without_ages:
        return MissingField.CHILD_AGES
    if trip.date_candidates:
        return MissingField.CONFIRM_DATE
    if trip.start_date is None:
        return MissingField.DATE
    return None
