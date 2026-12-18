"""Deterministic pricing, implementing the workbook's READ ME rules.

All arithmetic is exact (``Fraction``); rounding happens only where the rules say so.
The function is pure: same rate book, request, date and settings give the same result.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from typing import Any

from app.pricing.models import (
    MAX_EXTRA_BEDS_PER_ROOM,
    PUBLIC_BOOKING_CAP,
    SPECIALIST_MESSAGE,
    TRAVELLER_MESSAGES,
    LineItem,
    NoPrice,
    NoPriceReason,
    PricingResult,
    QuoteRequest,
    StaffQuote,
)
from app.rates.models import Currency, HotelRate, RateBook, RateSettings, TourRate, TourType

__all__ = ["PUBLIC_BOOKING_CAP", "price_tour"]

_CENT = Decimal("0.01")
_NO_STAFF_FLAG = {NoPriceReason.START_DATE_NOT_IN_FUTURE, NoPriceReason.NO_ADULT_TRAVELLER}


class _Refused(Exception):
    """Internal control flow; always converted to ``NoPrice`` before returning."""

    def __init__(self, reason: NoPriceReason, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


@dataclass
class _Costs:
    lines: list[LineItem] = field(default_factory=list)

    def add(
        self,
        code: str,
        description: str,
        quantity: int | Fraction,
        unit: Decimal,
        currency: Currency,
        source: str,
    ) -> None:
        if quantity == 0:
            return
        qty = _to_decimal(Fraction(quantity))
        self.lines.append(
            LineItem(
                code=code,
                description=description,
                quantity=qty,
                unit_amount=unit,
                currency=currency,
                amount=_to_decimal(Fraction(quantity) * Fraction(unit)),
                source=source,
            )
        )

    def total(self, currency: Currency) -> Fraction:
        return sum((Fraction(x.amount) for x in self.lines if x.currency is currency), Fraction(0))


def _to_decimal(value: Fraction) -> Decimal:
    return Decimal(value.numerator) / Decimal(value.denominator)


def _ceil_to(value: Fraction, step: Fraction) -> Fraction:
    units = -(-value.numerator * step.denominator // (value.denominator * step.numerator))
    return units * step


def _round_cents(value: Fraction) -> Decimal:
    return _to_decimal(value).quantize(_CENT, rounding=ROUND_HALF_UP)


def _check_request(book: RateBook, req: QuoteRequest, today: date, s: RateSettings) -> TourRate:
    tour = book.tours.get(req.tour_id)
    if tour is None:
        raise _Refused(NoPriceReason.TOUR_NOT_RATED, f"{req.tour_id} has no row on the Tours tab")
    if tour.not_launched:
        raise _Refused(
            NoPriceReason.TOUR_NOT_LAUNCHED,
            f"{tour.tour_id} costing note says {tour.notes!r} ({tour.provenance.get('notes')})",
        )
    party = req.party
    if party.adults == 0:
        raise _Refused(NoPriceReason.NO_ADULT_TRAVELLER, "no adult in the party")
    if party.headcount > PUBLIC_BOOKING_CAP or party.rated_travellers > s.max_group_size:
        raise _Refused(
            NoPriceReason.GROUP_TOO_LARGE,
            f"{party.headcount} people ({party.rated_travellers} rated); caps are "
            f"{PUBLIC_BOOKING_CAP} total and {s.max_group_size} rated",
        )
    if req.start_date <= today:
        raise _Refused(
            NoPriceReason.START_DATE_NOT_IN_FUTURE, f"start {req.start_date} is not after {today}"
        )
    if today > s.fx_valid_until:
        raise _Refused(
            NoPriceReason.FX_RATE_EXPIRED,
            f"FX rate valid until {s.fx_valid_until} ({s.provenance.get('fx_valid_until')})",
        )
    first, last = book.rate_period
    end = req.start_date + timedelta(days=tour.days - 1)
    if req.start_date < first or end > last:
        raise _Refused(
            NoPriceReason.OUTSIDE_RATE_PERIOD,
            f"trip {req.start_date} to {end} is outside the rate year {first} to {last}",
        )
    expected_days = 1 if tour.type is TourType.DAY_TOUR else tour.nights + 1
    if len(tour.hotel_ids) != tour.nights or tour.days != expected_days:
        raise _Refused(
            NoPriceReason.TOUR_DATA_INCONSISTENT,
            f"{tour.tour_id}: {tour.days} days, {tour.nights} nights, "
            f"{len(tour.hotel_ids)} hotel nights",
        )
    return tour


def _nightly_rate(book: RateBook, hotel_id: str, night: date, needed: dict[str, int]) -> HotelRate:
    if hotel_id in book.blocked_hotels:
        raise _Refused(
            NoPriceReason.RATE_INVALID,
            f"{hotel_id} is blocked: {book.blocked_hotels[hotel_id]}",
        )
    rows = book.hotel_rows_covering(hotel_id, night)
    if len(rows) > 1:
        # Any two rows covering the same night is ambiguous, even if today's room
        # types happen to match: we charge only from unambiguous coverage.
        cells = " & ".join(f"Hotels!{r.row}" for r in rows)
        raise _Refused(
            NoPriceReason.RATE_CONFLICT,
            f"{hotel_id} has {len(rows)} rate rows covering {night} ({cells})",
        )
    if not rows:
        cells = ", ".join(f"Hotels!{r.row}" for r in book.hotels if r.hotel_id == hotel_id)
        raise _Refused(
            NoPriceReason.RATE_NOT_FOUND,
            f"no {hotel_id} rate covers {night} (rows: {cells or 'none'})",
        )
    for room, count in needed.items():
        if count and getattr(rows[0], room) is None:
            raise _Refused(
                NoPriceReason.ROOM_RATE_MISSING,
                f"{hotel_id} has no {room} rate for {night} (Hotels!{rows[0].row})",
            )
    return rows[0]


def _nights(start: date, hotel_ids: tuple[str, ...]) -> Iterator[tuple[date, str]]:
    for offset, hotel_id in enumerate(hotel_ids):
        yield start + timedelta(days=offset), hotel_id


def _add_hotel_lines(book: RateBook, req: QuoteRequest, tour: TourRate, costs: _Costs) -> None:
    party = req.party
    needed = {
        "double": party.rated_adults // 2,
        "single": party.rated_adults % 2,
        "extra_bed": party.rated_children,
    }
    rooms = needed["double"] + needed["single"]
    if tour.hotel_ids and needed["extra_bed"] > rooms * MAX_EXTRA_BEDS_PER_ROOM:
        raise _Refused(
            NoPriceReason.ROOMING_UNSUPPORTED,
            f"{needed['extra_bed']} children aged 2-11 need extra beds but {rooms} room(s) "
            f"take at most {rooms * MAX_EXTRA_BEDS_PER_ROOM} (limit "
            f"{MAX_EXTRA_BEDS_PER_ROOM} per room)",
        )
    used: dict[tuple[int, str], int] = {}
    rows: dict[int, HotelRate] = {}
    for night, hotel_id in _nights(req.start_date, tour.hotel_ids):
        row = _nightly_rate(book, hotel_id, night, needed)
        rows[row.row] = row
        for room, count in needed.items():
            if count:
                used[(row.row, room)] = used.get((row.row, room), 0) + count
    for (row_no, room), quantity in used.items():
        row = rows[row_no]
        unit = getattr(row, room)
        costs.add(
            f"room_{room}",
            f"{row.name} {room.replace('_', ' ')} ({row.season})",
            quantity,
            unit,
            row.currency,
            row.provenance[room],
        )


def _base_costs(book: RateBook, req: QuoteRequest, tour: TourRate) -> tuple[_Costs, str]:
    party, days = req.party, tour.days
    vehicle = book.vehicle_for(party.rated_travellers)
    if vehicle is None:
        raise _Refused(
            NoPriceReason.VEHICLE_NOT_AVAILABLE,
            f"no vehicle band for {party.rated_travellers} travellers",
        )
    p, lkr = tour.provenance, Currency.LKR
    costs = _Costs()
    costs.add("guide", f"Guide, {days} day(s)", days, tour.guide_per_day, lkr, p["guide_per_day"])
    costs.add(
        "vehicle", f"{vehicle.name}, {days} day(s)", days, vehicle.per_day_lkr, lkr, vehicle.source
    )
    costs.add(
        "entrance_adult",
        "Entrance, adult rate",
        party.rated_adults,
        tour.entrance_adult,
        lkr,
        p["entrance_adult"],
    )
    costs.add(
        "entrance_child",
        "Entrance, child rate",
        party.rated_children,
        tour.entrance_child,
        lkr,
        p["entrance_child"],
    )
    costs.add(
        "meals_adult",
        "Meals, adult",
        party.rated_adults * days,
        tour.meals_per_adult_per_day,
        lkr,
        p["meals_per_adult_per_day"],
    )
    costs.add(
        "meals_child",
        "Meals, child (50%)",
        party.rated_children * days,
        tour.meals_per_adult_per_day / 2,
        lkr,
        p["meals_per_adult_per_day"],
    )
    return costs, vehicle.name


def _settings_snapshot(s: RateSettings) -> dict[str, Any]:
    data = s.model_dump(mode="json", exclude={"provenance", "overridden"})
    data["overridden"] = sorted(s.overridden)
    return data


def _build_quote(book: RateBook, req: QuoteRequest, today: date, s: RateSettings) -> StaffQuote:
    tour = _check_request(book, req, today, s)
    costs, vehicle = _base_costs(book, req, tour)
    _add_hotel_lines(book, req, tour, costs)

    cost_lkr = costs.total(Currency.LKR)
    cost_usd_native = costs.total(Currency.USD)
    cost_usd = cost_lkr / Fraction(s.fx_lkr_per_usd) + cost_usd_native
    is_day = tour.type is TourType.DAY_TOUR
    margin = s.day_tour_margin if is_day else s.multi_day_tour_margin
    price = _ceil_to(cost_usd / (1 - Fraction(margin)), Fraction(s.rounding_step_usd))
    if price <= 0:
        # Checked before the gross-profit division below, which would fail on zero.
        raise _Refused(
            NoPriceReason.TOUR_DATA_INCONSISTENT,
            f"computed a non-positive price {_to_decimal(price)} for {req}",
        )

    days_ahead = (req.start_date - today).days
    pay_in_full = is_day or days_ahead <= s.full_payment_window_days
    deposit = (
        price if pay_in_full else _ceil_to(price * Fraction(s.multi_day_deposit_rate), Fraction(1))
    )
    balance_due = (
        None if deposit == price else req.start_date - timedelta(days=s.full_payment_window_days)
    )

    return StaffQuote(
        request=req,
        tour_name=tour.name,
        tour_type=tour.type,
        end_date=req.start_date + timedelta(days=tour.days - 1),
        vehicle=vehicle,
        line_items=tuple(costs.lines),
        cost_lkr=_to_decimal(cost_lkr),
        cost_usd_native=_to_decimal(cost_usd_native),
        cost_usd=_round_cents(cost_usd),
        price_usd=_to_decimal(price),
        deposit_usd=_to_decimal(deposit),
        balance_due_date=balance_due,
        margin_applied=margin,
        gross_profit_pct=_round_cents((price - cost_usd) / price * 100),
        settings_snapshot=_settings_snapshot(s),
        rate_book_sha256=book.source_sha256,
        quoted_on=today,
    )


def price_tour(
    book: RateBook,
    request: QuoteRequest,
    *,
    today: date,
    settings: RateSettings | None = None,
) -> PricingResult:
    """Price a published tour, or explain why no price can be shown."""
    effective = settings or book.settings
    try:
        quote = _build_quote(book, request, today, effective)
    except _Refused as refused:
        return NoPrice(
            reason=refused.reason,
            staff_flag=refused.reason not in _NO_STAFF_FLAG,
            staff_detail=refused.detail,
            traveller_message=TRAVELLER_MESSAGES.get(refused.reason, SPECIALIST_MESSAGE),
            request=request,
        )
    return quote
