"""Quotes and enquiries saved for staff (R5, R6, R7).

Every priced quote is saved with its full staff detail (cost, price, gross profit,
provenance) and the trace that produced it. Every no-price case is saved as a flagged
enquiry with its reason. The traveller only ever sees the public reference.

``QuoteStore`` is the interface; ``InMemoryQuoteStore`` serves tests and local runs, and
the PostgreSQL implementation (``app.booking.pg_store``) is used with Compose.
"""

from __future__ import annotations

import secrets
import string
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from app.pricing.models import NoPrice, StaffQuote

_ALPHABET = string.ascii_uppercase + string.digits


def new_reference(prefix: Literal["Q", "E"]) -> str:
    return f"{prefix}-" + "".join(secrets.choice(_ALPHABET) for _ in range(10))


@dataclass(frozen=True)
class SavedQuote:
    quote_id: str
    thread_ref: str
    quote: StaffQuote
    trace_id: str | None
    created_at: datetime


@dataclass(frozen=True)
class SavedEnquiry:
    enquiry_id: str
    thread_ref: str
    kind: Literal["no_price", "custom_trip", "not_in_catalogue", "booking_help"]
    reason: str
    staff_flag: bool
    summary: dict[str, Any]
    trace_id: str | None
    created_at: datetime
    quote_id: str | None = None


class QuoteStore(Protocol):
    async def save_quote(
        self, *, thread_ref: str, quote: StaffQuote, trace_id: str | None
    ) -> SavedQuote: ...

    async def save_enquiry(
        self,
        *,
        thread_ref: str,
        kind: Literal["no_price", "custom_trip", "not_in_catalogue", "booking_help"],
        reason: str,
        staff_flag: bool,
        summary: dict[str, Any],
        trace_id: str | None,
        quote_id: str | None = None,
    ) -> SavedEnquiry: ...

    async def get_quote(self, quote_id: str, *, thread_ref: str) -> SavedQuote | None: ...


def enquiry_from_no_price(result: NoPrice) -> dict[str, Any]:
    """Staff-facing summary of a no-price case (never shown to the traveller)."""
    req = result.request
    return {
        "tour_id": req.tour_id,
        "start_date": req.start_date.isoformat(),
        "adults": req.party.adults,
        "child_ages": list(req.party.child_ages),
        "reason": result.reason.value,
        "detail": result.staff_detail,
    }


@dataclass
class InMemoryQuoteStore:
    quotes: dict[str, SavedQuote] = field(default_factory=dict)
    enquiries: dict[str, SavedEnquiry] = field(default_factory=dict)

    async def save_quote(
        self, *, thread_ref: str, quote: StaffQuote, trace_id: str | None
    ) -> SavedQuote:
        saved = SavedQuote(new_reference("Q"), thread_ref, quote, trace_id, datetime.now(UTC))
        self.quotes[saved.quote_id] = saved
        return saved

    async def save_enquiry(
        self,
        *,
        thread_ref: str,
        kind: Literal["no_price", "custom_trip", "not_in_catalogue", "booking_help"],
        reason: str,
        staff_flag: bool,
        summary: dict[str, Any],
        trace_id: str | None,
        quote_id: str | None = None,
    ) -> SavedEnquiry:
        saved = SavedEnquiry(
            new_reference("E"),
            thread_ref,
            kind,
            reason,
            staff_flag,
            summary,
            trace_id,
            datetime.now(UTC),
            quote_id,
        )
        self.enquiries[saved.enquiry_id] = saved
        return saved

    async def get_quote(self, quote_id: str, *, thread_ref: str) -> SavedQuote | None:
        saved = self.quotes.get(quote_id)
        # Ownership: a quote is only visible to the conversation that created it.
        return saved if saved is not None and saved.thread_ref == thread_ref else None
