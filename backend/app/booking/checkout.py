"""Mock booking and payment (plan section 5, "Quotes and checkout").

No card details are collected: the traveller picks a test outcome. Rules enforced here:
- the quote must belong to the caller (otherwise "not found", revealing nothing);
- the price is checked against today's rates before any payment; if it changed, a new
  quote is saved and the traveller must confirm it;
- every attempt has an idempotency key; repeating a key returns the same result, and a
  quote that is already booked is never charged or booked again;
- "paid but booking failed" is retried by re-running only the booking step.
Contact details are stored with the checkout for staff and never logged or traced.
"""

from __future__ import annotations

import logging
import re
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
    async def by_key(self, key: str) -> CheckoutAttempt | None: ...

    async def confirmed_for_quote(self, quote_id: str) -> CheckoutAttempt | None: ...

    async def save(self, attempt: CheckoutAttempt, contact: Contact | None = None) -> None: ...


@dataclass
class InMemoryCheckoutRepo:
    rows: dict[str, CheckoutAttempt] = field(default_factory=dict)

    async def by_key(self, key: str) -> CheckoutAttempt | None:
        return next((r for r in self.rows.values() if r.idempotency_key == key), None)

    async def confirmed_for_quote(self, quote_id: str) -> CheckoutAttempt | None:
        return next(
            (
                r
                for r in self.rows.values()
                if r.quote_id == quote_id and r.booking_state == "confirmed"
            ),
            None,
        )

    async def save(self, attempt: CheckoutAttempt, contact: Contact | None = None) -> None:
        self.rows[attempt.checkout_id] = attempt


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


@dataclass(frozen=True)
class CheckoutService:
    store: QuoteStore
    repo: CheckoutRepo
    rate_book: RateBook
    clock: Clock
    pricing_settings: RateSettings | None = None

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

        fresh = price_tour(
            self.rate_book,
            saved.quote.request,
            today=self.clock.today(),
            settings=self.pricing_settings,
        )
        if not isinstance(fresh, StaffQuote):
            await self.store.save_enquiry(
                thread_ref=owner,
                kind="booking_help",
                reason=f"revalidation:{fresh.reason.value}",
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
        await self.repo.save(attempt, request.contact)
        return await self._resume(attempt)

    async def _resume(self, attempt: CheckoutAttempt) -> CheckoutResult:
        if attempt.booking_state == "confirmed":
            return self._confirmed(attempt)
        if attempt.payment_state == "declined":
            return CheckoutResult(status="declined", message=DECLINED, retry_allowed=True)
        if attempt.payment_state == "pending":
            if attempt.method == "test-decline":
                declined = replace(attempt, payment_state="declined", updated_at=datetime.now(UTC))
                await self.repo.save(declined)
                return CheckoutResult(status="declined", message=DECLINED, retry_allowed=True)
            attempt = replace(
                attempt, payment_state="paid", payments_taken=attempt.payments_taken + 1
            )
            await self.repo.save(attempt)
        return await self._book(attempt)

    async def _book(self, attempt: CheckoutAttempt) -> CheckoutResult:
        tries = attempt.booking_attempts + 1
        fails = attempt.method == "test-booking-fails" and tries == 1
        if fails:
            failed = replace(
                attempt,
                booking_state="failed",
                booking_attempts=tries,
                updated_at=datetime.now(UTC),
            )
            await self.repo.save(failed)
            saved = await self.store.get_quote(attempt.quote_id, thread_ref=attempt.owner)
            await self.store.save_enquiry(
                thread_ref=attempt.owner,
                kind="booking_help",
                reason="booking_failed_after_payment",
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
        await self.repo.save(confirmed)
        await self._record_booking(confirmed)
        return self._confirmed(confirmed)

    async def _record_booking(self, attempt: CheckoutAttempt) -> None:
        """Close the staff enquiry for this quote. Never fails the (already paid) booking."""
        try:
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

    async def by_key(self, key: str) -> CheckoutAttempt | None:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute("SELECT * FROM checkouts WHERE idempotency_key = %s", (key,))
            ).fetchone()
        return self._row(row) if row else None

    async def confirmed_for_quote(self, quote_id: str) -> CheckoutAttempt | None:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    "SELECT * FROM checkouts WHERE quote_id = %s AND booking_state = 'confirmed' "
                    "LIMIT 1",
                    (quote_id,),
                )
            ).fetchone()
        return self._row(row) if row else None

    async def save(self, attempt: CheckoutAttempt, contact: Contact | None = None) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                """
                INSERT INTO checkouts (checkout_id, quote_id, thread_ref, idempotency_key,
                    payment_state, booking_state, amount_usd, booking_ref, attempts,
                    method, contact)
                VALUES (%(id)s, %(q)s, %(o)s, %(k)s, %(p)s, %(b)s, %(a)s, %(ref)s,
                        %(n)s, %(m)s, %(c)s)
                ON CONFLICT (checkout_id) DO UPDATE SET
                    payment_state = EXCLUDED.payment_state, booking_state = EXCLUDED.booking_state,
                    booking_ref = EXCLUDED.booking_ref, attempts = EXCLUDED.attempts,
                    updated_at = now()
                """,
                {
                    "id": attempt.checkout_id,
                    "q": attempt.quote_id,
                    "o": attempt.owner,
                    "k": attempt.idempotency_key,
                    "p": attempt.payment_state,
                    "b": attempt.booking_state,
                    "a": attempt.amount_usd,
                    "ref": attempt.booking_ref,
                    "n": max(1, attempt.booking_attempts),
                    "m": attempt.method,
                    "c": Jsonb(contact.model_dump() if contact else {}),
                },
            )
