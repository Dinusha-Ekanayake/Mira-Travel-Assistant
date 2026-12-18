"""Mira's MCP tools as plain async services, over the same code the website uses.

- ``search_tours`` returns only published tours, each with citable section ids.
- ``get_quote`` runs the website's pricing function, saves the quote for staff exactly
  as the website does, and returns the same public fields as the website's price card,
  or a typed no-price result. Drafts, expired offers and cost detail never appear.
- ``create_enquiry`` needs explicit confirmation and an idempotency key, accepts either
  a quote reference the same caller created or a published tour and trip details, and
  returns a private enquiry reference. It takes no contact details.

Every call is one root trace (channel "mcp") with child spans from the shared services.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections import defaultdict, deque
from datetime import date
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.agent.nodes.pricing_node import price_card, travellers_label
from app.booking.store import QuoteStore, enquiry_from_no_price
from app.clock import Clock
from app.content.catalogue import Catalogue
from app.content.models import DocType, Document
from app.mira_mcp.idempotency import IdempotencyStore
from app.observability.tracing import get_tracing
from app.pricing.engine import price_tour
from app.pricing.models import NoPrice, Party, QuoteRequest, StaffQuote
from app.rates.models import RateBook, RateSettings
from app.security.tokens import owner_ref

SUMMARY_CHARS = 280
MAX_WRITES = 30
WINDOW_SECONDS = 600.0
LIMITED = "Too many quotes or enquiries from this client. Try again in a few minutes."
NO_CONTACT = (
    "The note must not contain email addresses or phone numbers. A specialist follows up "
    "through the enquiry reference; contact details are taken only on the website."
)
_KEY = re.compile(r"^[A-Za-z0-9_-]{8,80}$")
_EMAIL = re.compile(r"[^\s@<>()]+@[^\s@<>()]+\.[A-Za-z]{2,}")
# Dates are not phone numbers: drop them before looking for long runs of digits.
_DATE = re.compile(r"\b\d{4}-\d{1,2}-\d{1,2}\b|\b\d{1,2}[/.]\d{1,2}[/.]\d{2,4}\b")
_DIGIT_RUN = re.compile(r"\+?\d[\d\s().-]{5,}\d")


class ToolInputError(ValueError):
    """A caller mistake, reported back to the MCP client as a tool error."""


class _Out(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Citation(_Out):
    source_id: str
    title: str
    section: str


class TourMatch(_Out):
    tour_id: str
    title: str
    category: str | None
    duration: str | None
    summary: str
    citations: list[Citation]


class SearchResult(_Out):
    tours: list[TourMatch]
    note: str = "Published tours only. Prices come from get_quote, never from page text."


class QuoteResult(_Out):
    status: Literal["quoted", "needs_input", "specialist"]
    message: str
    quote_id: str | None = None
    enquiry_reference: str | None = None
    tour_id: str
    tour_name: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    travellers: str | None = None
    currency: Literal["USD"] = "USD"
    price_usd: int | None = None
    deposit_usd: int | None = None
    balance_usd: int | None = None
    balance_due_date: str | None = None
    payment_terms: Literal["full", "deposit"] | None = None


class EnquiryResult(_Out):
    status: Literal["received"]
    enquiry_reference: str
    message: str
    replayed: bool = False


class TripInput(_Out):
    tour_id: str = Field(pattern=r"^T\d{2,3}$")
    start_date: date
    adults: int = Field(ge=0, le=40)
    child_ages: list[int] = Field(default_factory=list, max_length=20)


class WriteLimiter:
    """Sliding-window cap on staff-visible writes (saved quotes, enquiries) per caller,
    so a misbehaving or prompt-injected client cannot flood the staff queue."""

    def __init__(self, max_writes: int = MAX_WRITES, window_seconds: float = WINDOW_SECONDS):
        self._max = max_writes
        self._window = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, principal: str) -> bool:
        now = time.monotonic()
        hits = self._hits[principal]
        while hits and now - hits[0] > self._window:
            hits.popleft()
        if len(hits) >= self._max:
            return False
        hits.append(now)
        return True


class MiraTools:
    def __init__(
        self,
        *,
        catalogue: Catalogue,
        rate_book: RateBook,
        store: QuoteStore,
        idempotency: IdempotencyStore,
        clock: Clock,
        pricing_settings: RateSettings | None = None,
        limiter: WriteLimiter | None = None,
    ) -> None:
        self._catalogue = catalogue
        self._rate_book = rate_book
        self._store = store
        self._idempotency = idempotency
        self._clock = clock
        self._pricing_settings = pricing_settings
        self._limiter = limiter or WriteLimiter()

    # search_tours -----------------------------------------------------------------

    async def search_tours(self, principal: str, query: str, limit: int = 5) -> SearchResult:
        query = query.strip()
        if not 1 <= len(query) <= 200:
            raise ToolInputError("query must be 1 to 200 characters")
        limit = max(1, min(limit, 10))
        tracing = get_tracing()
        with (
            tracing.turn(f"mcp:{principal}", channel="mcp", name="mcp-search_tours"),
            tracing.span("retrieval", kind="retriever", input={"chars": len(query)}) as span,
        ):
            tours = self._rank_tours(query, limit)
            span.update(output={"tour_ids": [t.tour_id for t in tours]})
        return SearchResult(tours=tours)

    def _rank_tours(self, query: str, limit: int) -> list[TourMatch]:
        by_tour: dict[str, list[Citation]] = {}
        for hit in self._catalogue.search(query, limit=30):
            doc = self._catalogue.public_document(hit.doc_id)
            if doc is None:
                continue
            cite = Citation(source_id=hit.section_id, title=doc.title, section=hit.section.heading)
            if doc.type is DocType.TOUR:
                by_tour.setdefault(doc.doc_id, []).append(cite)
            elif doc.type is DocType.DESTINATION:
                slug = Path(doc.source_path).stem
                for tour in self._catalogue.public_documents(DocType.TOUR):
                    if slug in tour.destinations:
                        by_tour.setdefault(tour.doc_id, []).append(cite)
        matches = []
        for tour_id, cites in list(by_tour.items())[:limit]:
            doc = self._catalogue.public_document(tour_id)
            if doc is not None:
                matches.append(_match(doc, cites))
        return matches

    # get_quote --------------------------------------------------------------------

    async def get_quote(self, principal: str, trip: TripInput) -> QuoteResult:
        self._require_public_tour(trip.tour_id)
        request = _request(trip)
        if not self._limiter.allow(principal):  # every quote is saved for staff
            raise ToolInputError(LIMITED)
        tracing = get_tracing()
        with tracing.turn(f"mcp:{principal}", channel="mcp", name="mcp-get_quote"):
            with tracing.span("pricing", kind="tool", input=_trace_input(trip)) as span:
                result = price_tour(
                    self._rate_book,
                    request,
                    today=self._clock.today(),
                    settings=self._pricing_settings,
                )
                span.update(output=_trace_output(result))
            trace_id = tracing.current_trace_id()
            if isinstance(result, StaffQuote):
                return await self._saved_quote(principal, result, trace_id)
            return await self._no_price(principal, result, trace_id)

    async def _saved_quote(
        self, principal: str, quote: StaffQuote, trace_id: str | None
    ) -> QuoteResult:
        with get_tracing().span("save_quote", kind="tool") as span:
            saved = await self._store.save_quote(
                thread_ref=_owner(principal), quote=quote, trace_id=trace_id
            )
            span.update(output={"quote_id": saved.quote_id})
        card = price_card(saved.quote_id, quote, year_inferred=False)  # the website's projection
        return QuoteResult(
            status="quoted",
            message="Quote from Ceylon Compass Holidays' current rates.",
            quote_id=saved.quote_id,
            tour_id=card.tour_id,
            tour_name=card.tour_name,
            start_date=card.start_date,
            end_date=card.end_date,
            travellers=card.travellers,
            price_usd=card.price_usd,
            deposit_usd=card.deposit_usd,
            balance_usd=card.balance_usd,
            balance_due_date=card.balance_due_date,
            payment_terms=card.payment_terms,
        )

    async def _no_price(self, principal: str, result: NoPrice, trace_id: str | None) -> QuoteResult:
        public = result.traveller_view()
        if not result.staff_flag:
            return QuoteResult(status="needs_input", message=public.message, tour_id=public.tour_id)
        with get_tracing().span("save_enquiry", kind="tool", input={"reason": result.reason.value}):
            enquiry = await self._store.save_enquiry(
                thread_ref=_owner(principal),
                kind="no_price",
                reason=result.reason.value,
                staff_flag=True,
                summary={**enquiry_from_no_price(result), "channel": "mcp"},
                trace_id=trace_id,
            )
        return QuoteResult(
            status="specialist",
            message=public.message,
            tour_id=public.tour_id,
            enquiry_reference=enquiry.enquiry_id,
        )

    # create_enquiry ---------------------------------------------------------------

    async def create_enquiry(
        self,
        principal: str,
        *,
        confirm: bool,
        idempotency_key: str,
        quote_id: str | None = None,
        trip: TripInput | None = None,
        note: str | None = None,
    ) -> EnquiryResult:
        if not confirm:
            raise ToolInputError(
                "Set confirm to true only after the traveller has agreed to send this enquiry."
            )
        if not _KEY.match(idempotency_key):
            raise ToolInputError("idempotency_key must be 8 to 80 letters, digits, - or _")
        if (quote_id is None) == (trip is None):
            raise ToolInputError("Give either quote_id or the trip details, not both.")
        if note is not None:
            note = note.strip() or None
        if note is not None and len(note) > 500:
            raise ToolInputError("note must be at most 500 characters")
        if note is not None and has_contact_details(note):
            raise ToolInputError(NO_CONTACT)
        request_hash = _hash(quote_id, trip, note)
        reservation = await self._idempotency.reserve(principal, idempotency_key, request_hash)
        if not reservation.is_new and reservation.result is not None:
            return EnquiryResult.model_validate({**reservation.result, "replayed": True})
        if not self._limiter.allow(principal):  # replays above are free; new work counts
            await self._idempotency.release(principal, idempotency_key)
            raise ToolInputError(LIMITED)
        try:
            result = await self._new_enquiry(principal, quote_id, trip, note)
        except Exception:
            # Failed before or while saving: let the caller retry with the same key.
            # A cancellation is not caught: the enquiry may exist, so the key stays reserved
            # (a retry is told to wait) rather than risking a duplicate.
            await self._idempotency.release(principal, idempotency_key)
            raise
        await self._idempotency.complete(principal, idempotency_key, result.model_dump(mode="json"))
        return result

    async def _new_enquiry(
        self, principal: str, quote_id: str | None, trip: TripInput | None, note: str | None
    ) -> EnquiryResult:
        owner = _owner(principal)
        summary: dict[str, Any] = {"channel": "mcp"}
        if quote_id is not None:
            saved = await self._store.get_quote(quote_id, thread_ref=owner)
            if saved is None:  # unknown, or created by another caller: same answer
                raise ToolInputError("No quote with that reference was created by this client.")
            summary.update(quote_id=quote_id, tour_id=saved.quote.request.tour_id)
        if trip is not None:
            self._require_public_tour(trip.tour_id)
            request = _request(trip)
            summary.update(
                tour_id=trip.tour_id,
                start_date=trip.start_date.isoformat(),
                adults=trip.adults,
                child_ages=list(trip.child_ages),
                travellers=travellers_label(request.party),
            )
        if note:
            summary["note"] = note
        tracing = get_tracing()
        with (
            tracing.turn(f"mcp:{principal}", channel="mcp", name="mcp-create_enquiry"),
            tracing.span("save_enquiry", kind="tool", input={"has_quote": bool(quote_id)}),
        ):
            enquiry = await self._store.save_enquiry(
                thread_ref=owner,
                kind="booking_help" if quote_id else "custom_trip",
                reason="mcp_enquiry",
                staff_flag=True,
                summary=summary,
                trace_id=tracing.current_trace_id(),
                quote_id=quote_id,
            )
        return EnquiryResult(
            status="received",
            enquiry_reference=enquiry.enquiry_id,
            message="A Ceylon Compass specialist will follow up. Quote this reference.",
        )

    def _require_public_tour(self, tour_id: str) -> None:
        doc = self._catalogue.public_document(tour_id)
        if doc is None or doc.type is not DocType.TOUR:
            # Drafts (T15) and expired offers (T14) look exactly like unknown tours.
            raise ToolInputError(f"{tour_id} is not a published tour. Use search_tours.")


def has_contact_details(text: str) -> bool:
    """True if ``text`` looks like it holds an email address or a phone number (seven or
    more digits in one run, dates excepted). MCP takes no contact details (decisions.md)."""
    if _EMAIL.search(text):
        return True
    without_dates = _DATE.sub(" ", text)
    return any(
        sum(ch.isdigit() for ch in m.group()) >= 7 for m in _DIGIT_RUN.finditer(without_dates)
    )


def _owner(principal: str) -> str:
    return owner_ref(f"mcp:{principal}")


def _request(trip: TripInput) -> QuoteRequest:
    try:
        party = Party(adults=trip.adults, child_ages=tuple(trip.child_ages))
    except ValueError as exc:
        raise ToolInputError("child_ages must be whole years from 0 to 17") from exc
    return QuoteRequest(tour_id=trip.tour_id, start_date=trip.start_date, party=party)


def _match(doc: Document, cites: list[Citation]) -> TourMatch:
    overview = next((s.text for s in doc.sections if s.heading == "Overview"), "")
    summary = overview if len(overview) <= SUMMARY_CHARS else overview[:SUMMARY_CHARS] + "…"
    return TourMatch(
        tour_id=doc.doc_id,
        title=doc.title,
        category=doc.category,
        duration=doc.duration,
        summary=summary,
        citations=cites[:3],
    )


def _hash(quote_id: str | None, trip: TripInput | None, note: str | None) -> str:
    body = {"q": quote_id, "t": trip.model_dump(mode="json") if trip else None, "n": note}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def _trace_input(trip: TripInput) -> dict[str, Any]:
    return {
        "tour_id": trip.tour_id,
        "start_date": trip.start_date.isoformat(),
        "adults": trip.adults,
        "child_ages": list(trip.child_ages),
    }


def _trace_output(result: StaffQuote | NoPrice) -> dict[str, Any]:
    if isinstance(result, StaffQuote):
        return {"price_usd": str(result.price_usd), "deposit_usd": str(result.deposit_usd)}
    return {"no_price": result.reason.value}
