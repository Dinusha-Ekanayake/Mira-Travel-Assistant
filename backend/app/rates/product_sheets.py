"""Readers for the Tours and Hotels tabs.

Failure policy: a bad tour row makes that tour unpriceable (handoff). A hotel with any
row the importer cannot trust (unreadable dates, unclear currency, implausible amount)
is *blocked*: every night at that hotel goes to a specialist, because a dropped row
could otherwise hide a conflicting rate.
"""

from __future__ import annotations

import re
from decimal import Decimal

from openpyxl.worksheet.worksheet import Worksheet
from pydantic import ValidationError

from app.rates.models import (
    Currency,
    HotelRate,
    ImportIssueCode,
    IssueSeverity,
    TourRate,
    TourType,
)
from app.rates.parsing import (
    CellParseError,
    clean_text,
    parse_hotel_ids,
    parse_int_cell,
    parse_tour_id,
)
from app.rates.sheet_reader import (
    CellReader,
    IssueLog,
    RateImportError,
    data_rows,
    find_column,
    header_map,
)

_USD_CONTRACT_NOTE = re.compile(r"^USD\b")
_MENTIONS_USD = re.compile(r"\bUSD\b", re.IGNORECASE)
# Plausible nightly room rates; anything outside suggests a currency or typing error.
PLAUSIBLE_ROOM_RATE = {
    Currency.LKR: (Decimal(1_000), Decimal(1_000_000)),
    Currency.USD: (Decimal(10), Decimal(5_000)),
}
_HOTEL_ID = re.compile(r"H\d{2}")
_DIGIT_LOOKALIKES = str.maketrans({"O": "0", "I": "1", "L": "1"})
_TOUR_MONEY = ("guide_per_day", "entrance_adult", "entrance_child", "meals_per_adult_per_day")


def _expected_days(tour_type: TourType, nights: int) -> int:
    return 1 if tour_type is TourType.DAY_TOUR else nights + 1


def read_tours(ws: Worksheet, issues: IssueLog) -> dict[str, TourRate]:
    reader = CellReader(ws, issues)
    h = header_map(ws, 1)
    cols = {
        "tour_id": find_column(h, "tour id"),
        "name": find_column(h, "tour", exact=True),
        "type": find_column(h, "type"),
        "days": find_column(h, "days"),
        "nights": find_column(h, "nights"),
        "guide_per_day": find_column(h, "guide"),
        "entrance_adult": find_column(h, "entrance adult"),
        "entrance_child": find_column(h, "entrance child"),
        "meals_per_adult_per_day": find_column(h, "meals"),
        "hotel_ids": find_column(h, "hotels"),
        "notes": find_column(h, "notes"),
    }
    tours: dict[str, TourRate] = {}
    # Every row whose id could be read, kept or not: a duplicate must cancel every row with
    # that id, even when the first copy was itself rejected for another reason.
    seen: dict[str, list[str]] = {}
    for row in data_rows(ws, 2):
        location = f"{ws.title}!{row}"
        raw_id = reader.raw(row, cols["tour_id"])
        try:
            tour_id = parse_tour_id(raw_id)
        except CellParseError as exc:
            issues.add(
                ImportIssueCode.UNPARSEABLE_CELL,
                IssueSeverity.ERROR,
                location,
                f"tour row skipped: {exc}",
            )
            continue
        seen.setdefault(tour_id, []).append(location)
        try:
            tour_type = TourType(str(reader.raw(row, cols["type"])).strip())
            days = parse_int_cell(reader.raw(row, cols["days"]))
            nights = parse_int_cell(reader.raw(row, cols["nights"]))
            hotel_ids = parse_hotel_ids(reader.raw(row, cols["hotel_ids"]))
        except (CellParseError, ValueError) as exc:
            issues.add(
                ImportIssueCode.UNPARSEABLE_CELL,
                IssueSeverity.ERROR,
                location,
                f"tour row skipped: {exc}",
            )
            continue
        if tour_id != str(raw_id).strip():
            issues.add(
                ImportIssueCode.TOUR_ID_NORMALISED,
                IssueSeverity.WARNING,
                reader.ref(row, cols["tour_id"]),
                f"tour id {raw_id!r} read as {tour_id}",
            )
        if len(seen[tour_id]) > 1:
            continue  # reported once, after every row has been read
        if days != _expected_days(tour_type, nights):
            issues.add(
                ImportIssueCode.TOUR_DATA_INCONSISTENT,
                IssueSeverity.ERROR,
                location,
                f"{tour_id}: {tour_type.value} with {days} days and {nights} nights",
            )
            continue
        money = {k: reader.money(row, cols[k]) for k in _TOUR_MONEY}
        if any(v is None for v in money.values()):
            issues.add(
                ImportIssueCode.BLANK_RATE,
                IssueSeverity.ERROR,
                location,
                f"tour {tour_id} has a blank or unreadable cost; it cannot be priced",
            )
            continue
        try:
            tours[tour_id] = TourRate(
                tour_id=tour_id,
                name=str(reader.raw(row, cols["name"])).strip(),
                type=tour_type,
                days=days,
                nights=nights,
                hotel_ids=hotel_ids,
                notes=clean_text(reader.raw(row, cols["notes"])),
                provenance={k: reader.ref(row, c) for k, c in cols.items()},
                **{k: v for k, v in money.items() if v is not None},
            )
        except ValidationError as exc:
            issues.add(
                ImportIssueCode.UNPARSEABLE_CELL,
                IssueSeverity.ERROR,
                location,
                f"tour {tour_id} rejected: {exc.errors()[0]['msg']}",
            )
    for tour_id, locations in seen.items():
        if len(locations) > 1:
            tours.pop(tour_id, None)
            issues.add(
                ImportIssueCode.DUPLICATE_ROW,
                IssueSeverity.ERROR,
                " & ".join(locations),
                f"tour {tour_id} appears on {len(locations)} rows; none of them is used, "
                "so it cannot be priced",
            )
    for tour in tours.values():
        if tour.not_launched:
            issues.add(
                ImportIssueCode.TOUR_NOT_LAUNCHED,
                IssueSeverity.WARNING,
                tour.provenance.get("notes", tour.tour_id),
                f"{tour.tour_id} note says {tour.notes!r}; it is not priced until launched",
            )
    return tours


def _row_currency(notes: str | None) -> Currency | None:
    """USD only when the note starts with "USD"; any other USD mention is unclear."""
    if notes and _USD_CONTRACT_NOTE.match(notes):
        return Currency.USD
    if notes and _MENTIONS_USD.search(notes):
        return None
    return Currency.LKR


def _room_amounts(
    reader: CellReader, row: int, cols: dict[str, int], currency: Currency, hotel_id: str
) -> tuple[dict[str, Decimal | None], str | None]:
    """Room rates for one row, plus a reason to block the hotel if they look wrong."""
    issues = reader.issues
    amounts: dict[str, Decimal | None] = {}
    low, high = PLAUSIBLE_ROOM_RATE[currency]
    for room in ("double", "single", "extra_bed"):
        amount = reader.money(row, cols[room], currency=currency)
        ref = reader.ref(row, cols[room])
        if amount is None:
            issues.add(
                ImportIssueCode.BLANK_RATE,
                IssueSeverity.WARNING,
                ref,
                f"{hotel_id} has no {room} rate",
            )
        elif amount == 0:
            issues.add(
                ImportIssueCode.ZERO_RATE,
                IssueSeverity.ERROR,
                ref,
                f"{hotel_id} {room} rate is 0; treated as unavailable",
            )
            amount = None
        elif not low <= amount <= high:
            return amounts, f"{ref} {currency.value} {amount} is outside {low}-{high}"
        amounts[room] = amount
    return amounts, None


def read_hotels(ws: Worksheet, issues: IssueLog) -> tuple[tuple[HotelRate, ...], dict[str, str]]:
    """Return usable hotel rows and the hotels blocked from pricing, with reasons."""
    reader = CellReader(ws, issues)
    header_row = next((r for r in range(1, 11) if reader.raw(r, 1) == "Hotel ID"), None)
    if header_row is None:
        raise RateImportError("Hotels tab header row not found")
    h = header_map(ws, header_row)
    cols = {
        "hotel_id": find_column(h, "hotel id"),
        "name": find_column(h, "hotel", exact=True),
        "season": find_column(h, "season"),
        "valid_from": find_column(h, "valid from"),
        "valid_to": find_column(h, "valid to"),
        "double": find_column(h, "double"),
        "single": find_column(h, "single"),
        "extra_bed": find_column(h, "extra bed"),
        "notes": find_column(h, "notes"),
    }
    rows: list[HotelRate] = []
    blocked: dict[str, str] = {}

    def block(hotel_id: str, location: str, reason: str) -> None:
        issues.add(
            ImportIssueCode.HOTEL_BLOCKED,
            IssueSeverity.ERROR,
            location,
            f"{hotel_id} blocked from pricing: {reason}",
        )
        blocked.setdefault(hotel_id, reason)

    dropped: list[tuple[str, str]] = []  # (location, raw id) of rows with an unreadable id
    for row in data_rows(ws, header_row + 1):
        location = f"{ws.title}!{row}"
        hotel_id = str(reader.raw(row, cols["hotel_id"]) or "").strip()
        if not _HOTEL_ID.fullmatch(hotel_id):
            dropped.append((location, hotel_id))
            continue
        notes = clean_text(reader.raw(row, cols["notes"]))
        currency = _row_currency(notes)
        valid_from = reader.date(row, cols["valid_from"])
        valid_to = reader.date(row, cols["valid_to"])
        if currency is None:
            block(hotel_id, location, f"currency unclear from note {notes!r}")
            continue
        if valid_from is None or valid_to is None or valid_from > valid_to:
            block(hotel_id, location, "rate dates unreadable or reversed")
            continue
        if currency is Currency.USD:
            issues.add(
                ImportIssueCode.USD_CONTRACT_RATE,
                IssueSeverity.INFO,
                location,
                f"rates in USD per the notes column ({notes!r})",
            )
        if notes and "?" in notes:
            issues.add(
                ImportIssueCode.SOURCE_NOTE,
                IssueSeverity.WARNING,
                location,
                f"unconfirmed note on rate row: {notes!r}",
            )
        amounts, implausible = _room_amounts(reader, row, cols, currency, hotel_id)
        if implausible:
            block(hotel_id, location, f"implausible amount ({implausible})")
            continue
        rows.append(
            HotelRate(
                hotel_id=hotel_id,
                name=str(reader.raw(row, cols["name"])).strip(),
                season=str(reader.raw(row, cols["season"])).strip(),
                valid_from=valid_from,
                valid_to=valid_to,
                currency=currency,
                notes=notes,
                row=row,
                provenance={k: reader.ref(row, c) for k, c in cols.items()},
                **amounts,
            )
        )
    known = {r.hotel_id for r in rows} | set(blocked)
    for location, raw_id in dropped:
        suspects = suspected_hotel_ids(raw_id, known)
        if suspects:
            # Probably a typo for a real hotel: the ignored row may hold a rate that
            # conflicts with the rows we kept, so that hotel cannot be priced safely.
            for hotel_id in sorted(suspects):
                block(hotel_id, location, f"a rate row has the malformed hotel id {raw_id!r}")
            continue
        issues.add(
            ImportIssueCode.UNPARSEABLE_CELL,
            IssueSeverity.WARNING,
            location,
            f"invalid hotel id {raw_id!r} matches no known hotel; row ignored",
        )
    return tuple(rows), blocked


def _edit_distance_at_most_one(a: str, b: str) -> bool:
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b, strict=True)) <= 1
    short, long_ = sorted((a, b), key=len)
    return any(long_[:i] + long_[i + 1 :] == short for i in range(len(long_)))


def suspected_hotel_ids(raw_id: str, known: set[str]) -> set[str]:
    """Known hotel ids a malformed id probably meant ("h03 ", "H 3", "HO3", "H033").

    Case, spaces, dashes, look-alike letters and a missing leading zero are folded first;
    otherwise every known id one edit away is a suspect.
    """
    folded = re.sub(r"[\s_\-.]", "", raw_id.upper())
    if folded.startswith("H"):
        folded = "H" + folded[1:].translate(_DIGIT_LOOKALIKES)
    if m := re.fullmatch(r"H(\d{1,2})", folded):
        # Only a hotel the sheet actually rates can be blocked; anything else just warns.
        return {f"H{int(m.group(1)):02d}"} & known
    return {k for k in known if _edit_distance_at_most_one(folded, k)} if folded else set()
