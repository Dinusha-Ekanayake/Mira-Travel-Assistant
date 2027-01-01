"""Quotes and enquiries saved for staff (R5, R6, R7).

Every priced quote is saved with its full staff detail (cost, price, gross profit,
provenance), the trace that produced it, and a private enquiry for follow-up. Every
no-price case is saved as a flagged enquiry with its reason. Travellers only ever see
the public reference.

``QuoteStore`` is the interface; ``InMemoryQuoteStore`` serves tests and local runs and
``PgQuoteStore`` (``app.booking.pg_store``) is used with PostgreSQL.
"""

from __future__ import annotations

import secrets
import string
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from app.pricing.models import NoPrice, StaffQuote

_ALPHABET = string.ascii_uppercase + string.digits

EnquiryKind = Literal[
    "quote", "no_price", "custom_trip", "not_in_catalogue", "booking_help", "question"
]
EnquiryStatus = Literal["new", "contacted", "quoted", "won", "lost"]
STATUSES: tuple[EnquiryStatus, ...] = ("new", "contacted", "quoted", "won", "lost")


def new_reference(prefix: Literal["Q", "E", "C", "B", "R"]) -> str:
    return f"{prefix}-" + "".join(secrets.choice(_ALPHABET) for _ in range(10))


@dataclass(frozen=True)
class SavedQuote:
    quote_id: str
    thread_ref: str
    quote: StaffQuote
    trace_id: str | None
    created_at: datetime
    enquiry_id: str | None = None


@dataclass(frozen=True)
class Note:
    author: str
    body: str
    created_at: datetime


@dataclass(frozen=True)
class SavedEnquiry:
    enquiry_id: str
    thread_ref: str
    kind: EnquiryKind
    reason: str
    staff_flag: bool
    summary: dict[str, Any]
    trace_id: str | None
    created_at: datetime
    quote_id: str | None = None
    status: EnquiryStatus = "new"
    notes: tuple[Note, ...] = ()


class QuoteStore(Protocol):
    async def save_quote(
        self, *, thread_ref: str, quote: StaffQuote, trace_id: str | None
    ) -> SavedQuote: ...

    async def save_enquiry(
        self,
        *,
        thread_ref: str,
        kind: EnquiryKind,
        reason: str,
        staff_flag: bool,
        summary: dict[str, Any],
        trace_id: str | None,
        quote_id: str | None = None,
    ) -> SavedEnquiry: ...

    async def get_quote(self, quote_id: str, *, thread_ref: str) -> SavedQuote | None: ...

    async def get_quote_for_staff(self, quote_id: str) -> SavedQuote | None: ...

    async def list_enquiries(
        self, *, status: EnquiryStatus | None = None, limit: int = 100
    ) -> list[SavedEnquiry]: ...

    async def get_enquiry(self, enquiry_id: str) -> SavedEnquiry | None: ...

    async def quote_enquiry_id(self, quote_id: str) -> str | None: ...

    async def open_enquiry_ids(self, quote_id: str, *, reason: str) -> list[str]:
        """Ids of the enquiries for this quote with this reason that are not won or lost."""
        ...

    async def add_note(self, enquiry_id: str, *, author: str, body: str) -> SavedEnquiry | None: ...

    async def set_status(
        self, enquiry_id: str, status: EnquiryStatus, *, actor: str
    ) -> SavedEnquiry | None: ...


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


def enquiry_from_quote(quote: StaffQuote) -> dict[str, Any]:
    req = quote.request
    return {
        "tour_id": req.tour_id,
        "tour_name": quote.tour_name,
        "start_date": req.start_date.isoformat(),
        "adults": req.party.adults,
        "child_ages": list(req.party.child_ages),
        "price_usd": str(quote.price_usd),
        "deposit_usd": str(quote.deposit_usd),
    }


@dataclass
class InMemoryQuoteStore:
    quotes: dict[str, SavedQuote] = field(default_factory=dict)
    enquiries: dict[str, SavedEnquiry] = field(default_factory=dict)

    async def save_quote(
        self, *, thread_ref: str, quote: StaffQuote, trace_id: str | None
    ) -> SavedQuote:
        quote_id = new_reference("Q")
        enquiry = await self.save_enquiry(
            thread_ref=thread_ref,
            kind="quote",
            reason="quote_given",
            staff_flag=False,
            summary=enquiry_from_quote(quote),
            trace_id=trace_id,
            quote_id=quote_id,
        )
        saved = SavedQuote(
            quote_id, thread_ref, quote, trace_id, datetime.now(UTC), enquiry.enquiry_id
        )
        self.quotes[quote_id] = saved
        return saved

    async def save_enquiry(
        self,
        *,
        thread_ref: str,
        kind: EnquiryKind,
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
            dict(summary),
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

    async def get_quote_for_staff(self, quote_id: str) -> SavedQuote | None:
        return self.quotes.get(quote_id)

    async def list_enquiries(
        self, *, status: EnquiryStatus | None = None, limit: int = 100
    ) -> list[SavedEnquiry]:
        rows = [e for e in self.enquiries.values() if status is None or e.status == status]
        return sorted(rows, key=lambda e: e.created_at, reverse=True)[:limit]

    async def get_enquiry(self, enquiry_id: str) -> SavedEnquiry | None:
        return self.enquiries.get(enquiry_id)

    async def quote_enquiry_id(self, quote_id: str) -> str | None:
        return next(
            (
                e.enquiry_id
                for e in self.enquiries.values()
                if e.quote_id == quote_id and e.kind == "quote"
            ),
            None,
        )

    async def open_enquiry_ids(self, quote_id: str, *, reason: str) -> list[str]:
        rows = sorted(self.enquiries.values(), key=lambda e: e.created_at)
        return [
            e.enquiry_id
            for e in rows
            if e.quote_id == quote_id and e.reason == reason and e.status not in ("won", "lost")
        ]

    async def add_note(self, enquiry_id: str, *, author: str, body: str) -> SavedEnquiry | None:
        current = self.enquiries.get(enquiry_id)
        if current is None:
            return None
        updated = replace(current, notes=(*current.notes, Note(author, body, datetime.now(UTC))))
        self.enquiries[enquiry_id] = updated
        return updated

    async def set_status(
        self, enquiry_id: str, status: EnquiryStatus, *, actor: str
    ) -> SavedEnquiry | None:
        current = self.enquiries.get(enquiry_id)
        if current is None:
            return None
        updated = replace(current, status=status)
        self.enquiries[enquiry_id] = updated
        return updated
