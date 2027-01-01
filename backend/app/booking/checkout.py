"""Mock booking and payment (plan section 5, "Quotes and checkout").

No card details are collected: the traveller picks a test outcome. Rules enforced here:
- the quote must belong to the caller (otherwise "not found", revealing nothing);
- the price is checked against today's rates before any payment; if it changed, a new
  quote is saved and the traveller must confirm it;
- every attempt has an idempotency key; repeating a key returns the same result, and a
  quote that is already booked is never charged or booked again;
- a quote has at most one open (pending or paid) payment: a request with any key
  resumes that attempt instead of charging again (contract with the web client);
- "paid but booking failed" is retried by re-running only the booking step.
Contact details are stored with the checkout for staff and never logged or traced.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal, Protocol

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.booking.store import QuoteStore, enquiry_from_quote, new_reference
from app.clock import Clock
from app.pricing.engine import price_tour
from app.pricing.models import StaffQuote
from app.rates.models import RateBook, RateSettings

SYSTEM_ACTOR = "checkout"
# How many lost compare-and-set races one request tolerates before giving up (each lost
# race means another request moved the attempt on, so a handful is plenty).
MAX_STATE_RACES = 6
logger = logging.getLogger("mira.checkout")

PaymentMethod = Literal["test-approve", "test-decline", "test-booking-fails"]
CheckoutStatus = Literal[
    "confirmed", "declined", "booking_failed", "price_changed", "unavailable", "not_found"
]
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[A-Za-z]{2,}$")
_PHONE = re.compile(r"^\+?[0-9 ()-]{6,20}$")


class Contact(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=100)
    email: str = Field(max_length=254)
    phone: str | None = Field(default=None, max_length=20)

    @field_validator("email")
    @classmethod
    def _email(cls, value: str) -> str:
        if not _EMAIL.match(value):
            raise ValueError("enter a valid email address")
        return value.lower()

    @field_validator("phone")
    @classmethod
    def _phone(cls, value: str | None) -> str | None:
        if value and not _PHONE.match(value):
            raise ValueError("enter a valid phone number")
        return value or None


class CheckoutRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    quote_id: str = Field(pattern=r"^Q-[A-Z0-9]{6,20}$")
    contact: Contact
    method: PaymentMethod
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9-]{16,64}$")


class CheckoutResult(BaseModel):
    status: CheckoutStatus
    message: str
    retry_allowed: bool = False
    booking_ref: str | None = None
    new_quote_id: str | None = None


@dataclass(frozen=True)
class CheckoutAttempt:
    checkout_id: str
    quote_id: str
    owner: str
    idempotency_key: str
    method: PaymentMethod
    amount_usd: Decimal
    payment_state: Literal["pending", "paid", "declined"] = "pending"
    booking_state: Literal["pending", "confirmed", "failed"] = "pending"
    booking_ref: str | None = None
    payments_taken: int = 0
    booking_attempts: int = 0
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))


class CheckoutRepo(Protocol):
    """Checkout attempts. Two invariants hold even under concurrent requests:
    an idempotency key names one attempt, and a quote has at most one open (pending or
    paid) attempt. State changes are compare-and-set, so only one request can take the
    payment or confirm the booking for an attempt.
    """

    async def by_key(self, key: str) -> CheckoutAttempt | None: ...

    async def get(self, checkout_id: str) -> CheckoutAttempt | None: ...

    async def confirmed_for_quote(self, quote_id: str) -> CheckoutAttempt | None: ...

    async def open_attempt_for_quote(self, quote_id: str) -> CheckoutAttempt | None:
        """The quote's pending or paid attempt, if any (there is at most one)."""
        ...

    async def create(self, attempt: CheckoutAttempt, contact: Contact) -> CheckoutAttempt:
        """Store a new attempt, or return the attempt that already holds its idempotency
        key or its quote's open slot (which may belong to another key)."""
        ...

    async def update(
        self, attempt: CheckoutAttempt, *, expected: CheckoutAttempt
    ) -> CheckoutAttempt | None:
        """Write ``attempt`` only if the stored row still matches ``expected``'s states
        and booking count; None when another request changed it first."""
        ...


def _open(attempt: CheckoutAttempt) -> bool:
    return attempt.payment_state in ("pending", "paid")


def _same_state(a: CheckoutAttempt, b: CheckoutAttempt) -> bool:
    return (a.payment_state, a.booking_state, a.booking_attempts) == (
        b.payment_state,
        b.booking_state,
        b.booking_attempts,
    )


@dataclass
class InMemoryCheckoutRepo:
    rows: dict[str, CheckoutAttempt] = field(default_factory=dict)

    async def by_key(self, key: str) -> CheckoutAttempt | None:
        return next((r for r in self.rows.values() if r.idempotency_key == key), None)

    async def get(self, checkout_id: str) -> CheckoutAttempt | None:
        return self.rows.get(checkout_id)

    async def confirmed_for_quote(self, quote_id: str) -> CheckoutAttempt | None:
        return next(
            (
                r
                for r in self.rows.values()
                if r.quote_id == quote_id and r.booking_state == "confirmed"
            ),
            None,
        )

    async def open_attempt_for_quote(self, quote_id: str) -> CheckoutAttempt | None:
        return next((r for r in self.rows.values() if r.quote_id == quote_id and _open(r)), None)

    async def create(self, attempt: CheckoutAttempt, contact: Contact) -> CheckoutAttempt:
        # No await between the checks and the insert: atomic on the event loop.
        holder = next(
            (
                r
                for r in self.rows.values()
                if r.idempotency_key == attempt.idempotency_key
                or (r.quote_id == attempt.quote_id and _open(r))
            ),
            None,
        )
        if holder is not None:
            return holder
        self.rows[attempt.checkout_id] = attempt
        return attempt

    async def update(
        self, attempt: CheckoutAttempt, *, expected: CheckoutAttempt
    ) -> CheckoutAttempt | None:
        current = self.rows.get(attempt.checkout_id)
        if current is None or not _same_state(current, expected):
            return None
        self.rows[attempt.checkout_id] = attempt
        return attempt


DECLINED = (
    "Your payment was declined. No money was taken. You can try another card, "
    "or ask our team to help you book."
)
BOOKING_FAILED = (
    "Your payment went through, but we couldn't confirm the booking just now. "
    "Please try again: you won't be charged twice. Our team has also been told and "
    "will confirm it with you."
)
NOT_FOUND = "I couldn't find that quote. Please ask me for a new one."
PRICE_CHANGED = (
    "Our rates have changed since this quote, so I've prepared an updated quote. "
    "Please check it before you book."
)
UNAVAILABLE = (
    "I can't confirm this trip at today's rates. A specialist will check it and get back to you."
)


BOOKING_FAILED_REASON = "booking_failed_after_payment"


@dataclass(frozen=True)
class CheckoutService:
    store: QuoteStore
    repo: CheckoutRepo
    rate_book: RateBook
    clock: Clock
    pricing_settings: RateSettings | None = None
    # Whether a tour is still published. A quote for a tour withdrawn from the website
    # after it was quoted is handed to a specialist instead of being charged.
    is_public_tour: Callable[[str], bool] | None = None

    async def checkout(self, request: CheckoutRequest, *, owner: str) -> CheckoutResult:
        saved = await self.store.get_quote(request.quote_id, thread_ref=owner)
        if saved is None:
            return CheckoutResult(status="not_found", message=NOT_FOUND)

        booked = await self.repo.confirmed_for_quote(request.quote_id)
        if booked is not None:
            return self._confirmed(booked)

        existing = await self.repo.by_key(request.idempotency_key)
        if existing is not None:
            if existing.quote_id != request.quote_id or existing.owner != owner:
                return CheckoutResult(status="not_found", message=NOT_FOUND)
            return await self._resume(existing)

        # A payment already in progress or taken for this quote is finished, never repeated,
        # whatever key this request carries (for example after "paid but booking failed").
        open_attempt = await self.repo.open_attempt_for_quote(request.quote_id)
        if open_attempt is not None:
            if open_attempt.owner != owner:
                return CheckoutResult(status="not_found", message=NOT_FOUND)
            return await self._resume(open_attempt)

        withdrawn = self.is_public_tour is not None and not self.is_public_tour(
            saved.quote.request.tour_id
        )
        fresh = price_tour(
            self.rate_book,
            saved.quote.request,
            today=self.clock.today(),
            settings=self.pricing_settings,
        )
        if withdrawn or not isinstance(fresh, StaffQuote):
            reason = fresh.reason.value if not isinstance(fresh, StaffQuote) else "tour_withdrawn"
            if withdrawn:
                reason = "tour_withdrawn"
            await self.store.save_enquiry(
                thread_ref=owner,
                kind="booking_help",
                reason=f"revalidation:{reason}",
                staff_flag=True,
                summary=enquiry_from_quote(saved.quote),
                trace_id=None,
                quote_id=saved.quote_id,
            )
            return CheckoutResult(status="unavailable", message=UNAVAILABLE)
        if (fresh.price_usd, fresh.deposit_usd) != (saved.quote.price_usd, saved.quote.deposit_usd):
            updated = await self.store.save_quote(thread_ref=owner, quote=fresh, trace_id=None)
            return CheckoutResult(
                status="price_changed", message=PRICE_CHANGED, new_quote_id=updated.quote_id
            )

        attempt = CheckoutAttempt(
            checkout_id=new_reference("C"),
            quote_id=saved.quote_id,
            owner=owner,
            idempotency_key=request.idempotency_key,
            method=request.method,
            amount_usd=saved.quote.deposit_usd,
        )
        stored = await self.repo.create(attempt, request.contact)
        if stored.quote_id != attempt.quote_id or stored.owner != owner:
            return CheckoutResult(status="not_found", message=NOT_FOUND)  # key used elsewhere
        return await self._resume(stored)

    async def _resume(self, attempt: CheckoutAttempt) -> CheckoutResult:
        """Drive an attempt to its outcome. Every state change is compare-and-set; a
        request that loses a race re-reads the attempt and reports what the winner did."""
        for _ in range(MAX_STATE_RACES):
            if attempt.booking_state == "confirmed":
                return self._confirmed(attempt)
            if attempt.payment_state == "declined":
                return CheckoutResult(status="declined", message=DECLINED, retry_allowed=True)
            if attempt.payment_state == "pending":
                if attempt.method == "test-decline":
                    target = replace(
                        attempt, payment_state="declined", updated_at=datetime.now(UTC)
                    )
                else:
                    target = replace(
                        attempt,
                        payment_state="paid",
                        payments_taken=attempt.payments_taken + 1,
                        updated_at=datetime.now(UTC),
                    )
                stored = await self.repo.update(target, expected=attempt)
                if stored is None:
                    attempt = await self._reload(attempt)
                    continue
                attempt = stored
                continue
            result = await self._book(attempt)
            if result is not None:
                return result
            attempt = await self._reload(attempt)
        raise RuntimeError(f"checkout {attempt.checkout_id} kept changing under this request")

    async def _reload(self, attempt: CheckoutAttempt) -> CheckoutAttempt:
        current = await self.repo.get(attempt.checkout_id)
        if current is None:  # rows are never deleted
            raise RuntimeError(f"checkout {attempt.checkout_id} disappeared")
        return current

    async def _book(self, attempt: CheckoutAttempt) -> CheckoutResult | None:
        """Book a paid attempt. None when another request booked or failed it first."""
        tries = attempt.booking_attempts + 1
        fails = attempt.method == "test-booking-fails" and tries == 1
        if fails:
            failed = replace(
                attempt,
                booking_state="failed",
                booking_attempts=tries,
                updated_at=datetime.now(UTC),
            )
            if await self.repo.update(failed, expected=attempt) is None:
                return None
            saved = await self.store.get_quote(attempt.quote_id, thread_ref=attempt.owner)
            await self.store.save_enquiry(
                thread_ref=attempt.owner,
                kind="booking_help",
                reason=BOOKING_FAILED_REASON,
                staff_flag=True,
                summary={
                    "checkout_id": attempt.checkout_id,
                    **(enquiry_from_quote(saved.quote) if saved else {}),
                },
                trace_id=None,
                quote_id=attempt.quote_id,
            )
            return CheckoutResult(
                status="booking_failed", message=BOOKING_FAILED, retry_allowed=True
            )
        confirmed = replace(
            attempt,
            booking_state="confirmed",
            booking_attempts=tries,
            booking_ref=new_reference("B"),
            updated_at=datetime.now(UTC),
        )
        if await self.repo.update(confirmed, expected=attempt) is None:
            return None
        await self._record_booking(confirmed)
        return self._confirmed(confirmed)

    async def _record_booking(self, attempt: CheckoutAttempt) -> None:
        """Close the staff enquiries for this quote. Never fails the (already paid) booking.

        The quote's enquiry becomes won. A "paid but booking failed" flag raised by an
        earlier try is closed too, with a note, since the retry has now booked it.
        """
        try:
            failed_flags = await self.store.open_enquiry_ids(
                attempt.quote_id, reason=BOOKING_FAILED_REASON
            )
            for flag_id in failed_flags:
                await self.store.set_status(flag_id, "won", actor=SYSTEM_ACTOR)
                await self.store.add_note(
                    flag_id,
                    author=SYSTEM_ACTOR,
                    body=f"Resolved: the retry booked it as {attempt.booking_ref} "
                    f"(checkout {attempt.checkout_id}). No action needed.",
                )
            enquiry_id = await self.store.quote_enquiry_id(attempt.quote_id)
            if enquiry_id is None:
                return
            await self.store.set_status(enquiry_id, "won", actor=SYSTEM_ACTOR)
            await self.store.add_note(
                enquiry_id,
                author=SYSTEM_ACTOR,
                body=f"Booked online: {attempt.booking_ref}, USD {attempt.amount_usd} paid "
                f"({attempt.method}), checkout {attempt.checkout_id}.",
            )
        except Exception:
            logger.exception("could not update the enquiry for checkout %s", attempt.checkout_id)

    @staticmethod
    def _confirmed(attempt: CheckoutAttempt) -> CheckoutResult:
        return CheckoutResult(
            status="confirmed",
            booking_ref=attempt.booking_ref,
            message=f"You're booked. Your reference is {attempt.booking_ref}. "
            "We'll email your confirmation and payment receipt.",
        )


class PgCheckoutRepo:
    """PostgreSQL attempts. The open-payment rule is also a partial unique index
    (``checkouts_one_open_payment``), and inserts use ON CONFLICT DO NOTHING, so two
    concurrent requests can never both create an attempt or both take a payment."""

    def __init__(self, pool: AsyncConnectionPool[Any]) -> None:
        self._pool = pool

    @staticmethod
    def _row(r: dict[str, Any]) -> CheckoutAttempt:
        return CheckoutAttempt(
            checkout_id=r["checkout_id"],
            quote_id=r["quote_id"],
            owner=r["thread_ref"],
            idempotency_key=r["idempotency_key"],
            method=r["method"],
            amount_usd=r["amount_usd"],
            payment_state=r["payment_state"],
            booking_state=r["booking_state"],
            booking_ref=r["booking_ref"],
            payments_taken=1 if r["payment_state"] == "paid" else 0,
            booking_attempts=r["attempts"],
            updated_at=r["updated_at"],
        )

    async def _one(self, sql: str, params: tuple[Any, ...]) -> CheckoutAttempt | None:
        async with self._pool.connection() as conn:
            row = await (await conn.execute(sql, params)).fetchone()
        return self._row(row) if row else None

    async def by_key(self, key: str) -> CheckoutAttempt | None:
        return await self._one("SELECT * FROM checkouts WHERE idempotency_key = %s", (key,))

    async def get(self, checkout_id: str) -> CheckoutAttempt | None:
        return await self._one("SELECT * FROM checkouts WHERE checkout_id = %s", (checkout_id,))

    async def confirmed_for_quote(self, quote_id: str) -> CheckoutAttempt | None:
        return await self._one(
            "SELECT * FROM checkouts WHERE quote_id = %s AND booking_state = 'confirmed' LIMIT 1",
            (quote_id,),
        )

    async def open_attempt_for_quote(self, quote_id: str) -> CheckoutAttempt | None:
        return await self._one(
            "SELECT * FROM checkouts WHERE quote_id = %s"
            " AND payment_state IN ('pending', 'paid') ORDER BY created_at LIMIT 1",
            (quote_id,),
        )

    async def create(self, attempt: CheckoutAttempt, contact: Contact) -> CheckoutAttempt:
        for _ in range(MAX_STATE_RACES):
            inserted = await self._one(
                """
                INSERT INTO checkouts (checkout_id, quote_id, thread_ref, idempotency_key,
                    payment_state, booking_state, amount_usd, booking_ref, attempts,
                    method, contact)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT DO NOTHING
                RETURNING *
                """,
                (
                    attempt.checkout_id,
                    attempt.quote_id,
                    attempt.owner,
                    attempt.idempotency_key,
                    attempt.payment_state,
                    attempt.booking_state,
                    attempt.amount_usd,
                    attempt.booking_ref,
                    attempt.booking_attempts,
                    attempt.method,
                    Jsonb(contact.model_dump()),
                ),
            )
            if inserted is not None:
                return inserted
            # Lost to a concurrent request: resume whatever now holds the key or the quote.
            holder = await self.by_key(attempt.idempotency_key)
            holder = holder or await self.open_attempt_for_quote(attempt.quote_id)
            if holder is not None:
                return holder
            # The conflicting attempt was declined meanwhile, freeing the quote: try again.
        raise RuntimeError(f"could not store checkout for quote {attempt.quote_id}")

    async def update(
        self, attempt: CheckoutAttempt, *, expected: CheckoutAttempt
    ) -> CheckoutAttempt | None:
        return await self._one(
            """
            UPDATE checkouts SET payment_state = %s, booking_state = %s, booking_ref = %s,
                attempts = %s, updated_at = now()
            WHERE checkout_id = %s
              AND payment_state = %s AND booking_state = %s AND attempts = %s
            RETURNING *
            """,
            (
                attempt.payment_state,
                attempt.booking_state,
                attempt.booking_ref,
                attempt.booking_attempts,
                attempt.checkout_id,
                expected.payment_state,
                expected.booking_state,
                expected.booking_attempts,
            ),
        )
