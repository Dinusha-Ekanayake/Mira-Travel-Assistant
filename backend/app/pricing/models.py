"""Quote requests and results.

``StaffQuote`` is private: it carries cost, margin and provenance. Travellers only ever
receive ``TravellerQuote`` via ``StaffQuote.traveller_view()``, which has no cost fields
by construction.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator

from app.rates.models import Currency, TourType

ADULT_RATE_AGE = 12  # Children 12 and over pay adult rates (policy P03).
INFANT_MAX_AGE = 1  # Infants under 2 travel free.
PUBLIC_BOOKING_CAP = 20  # Policy P01: private tours are for 1 to 20 travellers.
# READ ME rule 4 puts each child's extra bed "in a parent's room". A double holding two
# adults and two children (S03) is the largest family room the workbook prices; a third
# extra bed in one room is not something any of the contracted hotels is known to offer.
MAX_EXTRA_BEDS_PER_ROOM = 2
TOUR_ID_PATTERN = r"^T\d{2,3}$"


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Party(_Frozen):
    adults: int = Field(ge=0, le=100)
    child_ages: tuple[int, ...] = Field(default=(), max_length=50)

    @field_validator("child_ages")
    @classmethod
    def _ages_in_range(cls, ages: tuple[int, ...]) -> tuple[int, ...]:
        if any(age < 0 or age > 17 for age in ages):
            raise ValueError("child ages must be between 0 and 17")
        return ages

    @property
    def rated_adults(self) -> int:
        """Adults plus children charged adult rates."""
        return self.adults + sum(1 for a in self.child_ages if a >= ADULT_RATE_AGE)

    @property
    def rated_children(self) -> int:
        """Children aged 2-11: child entrance, half meals, extra bed."""
        return sum(1 for a in self.child_ages if INFANT_MAX_AGE < a < ADULT_RATE_AGE)

    @property
    def children_at_adult_rate(self) -> int:
        """Children aged 12-17: still children, but charged adult rates."""
        return sum(1 for a in self.child_ages if a >= ADULT_RATE_AGE)

    @property
    def infants(self) -> int:
        return sum(1 for a in self.child_ages if a <= INFANT_MAX_AGE)

    @property
    def rated_travellers(self) -> int:
        """Travellers counted for vehicle size and the workbook group cap."""
        return self.rated_adults + self.rated_children

    @property
    def headcount(self) -> int:
        """Everyone, infants included (public booking policy cap)."""
        return self.adults + len(self.child_ages)


class QuoteRequest(_Frozen):
    tour_id: str = Field(pattern=TOUR_ID_PATTERN)
    start_date: date
    party: Party


class LineItem(_Frozen):
    code: str
    description: str
    quantity: Decimal
    unit_amount: Decimal
    currency: Currency
    amount: Decimal
    source: str


class TravellerQuote(_Frozen):
    """Everything a traveller may see. No cost, margin or rate detail."""

    tour_id: str
    tour_name: str
    start_date: date
    end_date: date
    adults: int
    children: int  # aged 2-11, on child rates
    children_at_adult_rate: int  # aged 12-17, charged as adults
    infants: int
    currency: Literal["USD"] = "USD"
    price_usd: Decimal
    deposit_usd: Decimal
    balance_usd: Decimal
    balance_due_date: date | None
    payment_terms: Literal["full", "deposit"]


class StaffQuote(_Frozen):
    request: QuoteRequest
    tour_name: str
    tour_type: TourType
    end_date: date
    vehicle: str
    line_items: tuple[LineItem, ...]
    cost_lkr: Decimal
    cost_usd_native: Decimal
    cost_usd: Decimal
    price_usd: Decimal
    deposit_usd: Decimal
    balance_due_date: date | None
    margin_applied: Decimal
    gross_profit_pct: Decimal
    settings_snapshot: dict[str, Any]
    rate_book_sha256: str
    quoted_on: date

    @computed_field  # type: ignore[prop-decorator]
    @property
    def balance_usd(self) -> Decimal:
        return self.price_usd - self.deposit_usd

    @property
    def payment_terms(self) -> Literal["full", "deposit"]:
        return "full" if self.deposit_usd == self.price_usd else "deposit"

    def traveller_view(self) -> TravellerQuote:
        party = self.request.party
        return TravellerQuote(
            tour_id=self.request.tour_id,
            tour_name=self.tour_name,
            start_date=self.request.start_date,
            end_date=self.end_date,
            adults=party.adults,
            children=party.rated_children,
            children_at_adult_rate=party.children_at_adult_rate,
            infants=party.infants,
            price_usd=self.price_usd,
            deposit_usd=self.deposit_usd,
            balance_usd=self.balance_usd,
            balance_due_date=self.balance_due_date,
            payment_terms=self.payment_terms,
        )


class NoPriceReason(StrEnum):
    TOUR_NOT_RATED = "tour_not_rated"
    RATE_NOT_FOUND = "rate_not_found"
    RATE_CONFLICT = "rate_conflict"
    ROOM_RATE_MISSING = "room_rate_missing"
    VEHICLE_NOT_AVAILABLE = "vehicle_not_available"
    GROUP_TOO_LARGE = "group_too_large"
    OUTSIDE_RATE_PERIOD = "outside_rate_period"
    FX_RATE_EXPIRED = "fx_rate_expired"
    TOUR_DATA_INCONSISTENT = "tour_data_inconsistent"
    RATE_INVALID = "rate_invalid"
    START_DATE_NOT_IN_FUTURE = "start_date_not_in_future"
    NO_ADULT_TRAVELLER = "no_adult_traveller"
    ROOMING_UNSUPPORTED = "rooming_unsupported"
    TOUR_NOT_LAUNCHED = "tour_not_launched"


SPECIALIST_MESSAGE = (
    "I can't give you a confirmed price for this trip right now. "
    "One of our travel specialists will check the rates and confirm the price with you."
)

TRAVELLER_MESSAGES: dict[NoPriceReason, str] = {
    NoPriceReason.GROUP_TOO_LARGE: (
        "Our private tours are for up to 20 travellers. For a larger group, "
        "our team will put together a tailored quote."
    ),
    NoPriceReason.START_DATE_NOT_IN_FUTURE: "Please choose a start date after today.",
    NoPriceReason.NO_ADULT_TRAVELLER: "How many adults will be travelling?",
    NoPriceReason.ROOMING_UNSUPPORTED: (
        "I can't price the rooms for this group automatically. One of our travel specialists "
        "will suggest a room arrangement and confirm the price with you."
    ),
}


class TravellerNoPrice(_Frozen):
    """What a traveller sees when no price can be shown: a message, never the reason."""

    tour_id: str
    message: str
    specialist_follow_up: bool


class NoPrice(_Frozen):
    """No price may be shown. ``staff_flag`` marks cases a specialist must follow up.

    ``staff_detail`` holds internal cell references and must never reach a traveller;
    use ``traveller_view()`` for anything public.
    """

    reason: NoPriceReason
    staff_flag: bool
    staff_detail: str
    traveller_message: str
    request: QuoteRequest

    def traveller_view(self) -> TravellerNoPrice:
        return TravellerNoPrice(
            tour_id=self.request.tour_id,
            message=self.traveller_message,
            specialist_follow_up=self.staff_flag,
        )


PricingResult = StaffQuote | NoPrice
