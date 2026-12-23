"""Mock checkout: ownership, price revalidation, idempotency and safe recovery."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from app.booking.checkout import (
    CheckoutRequest,
    CheckoutService,
    Contact,
    InMemoryCheckoutRepo,
)
from app.booking.store import InMemoryQuoteStore
from app.clock import FixedClock
from app.pricing.engine import price_tour
from app.pricing.models import Party, QuoteRequest, StaffQuote
from app.rates.models import RateBook

pytestmark = pytest.mark.dataset
OWNER = "o-owner"
CONTACT = Contact(name="Test Traveller", email="traveller@example.org", phone="+44 20 7946 0000")


def _key() -> str:
    return uuid.uuid4().hex


Setup = tuple[CheckoutService, InMemoryQuoteStore, InMemoryCheckoutRepo, str]


def _setup(rate_book: RateBook) -> Setup:
    store, repo = InMemoryQuoteStore(), InMemoryCheckoutRepo()
    service = CheckoutService(
        store=store, repo=repo, rate_book=rate_book, clock=FixedClock(date(2026, 11, 19))
    )
    quote = price_tour(
        rate_book,
        QuoteRequest(tour_id="T09", start_date=date(2027, 5, 3), party=Party(adults=2)),
        today=date(2026, 11, 19),
    )
    assert isinstance(quote, StaffQuote)
    saved = asyncio.run(store.save_quote(thread_ref=OWNER, quote=quote, trace_id=None))
    return service, store, repo, saved.quote_id


def _checkout(
    service: CheckoutService, quote_id: str, method: str, key: str, owner: str = OWNER
) -> Any:
    request = CheckoutRequest(
        quote_id=quote_id,
        contact=CONTACT,
        method=method,
        idempotency_key=key,  # type: ignore[arg-type]
    )
    return asyncio.run(service.checkout(request, owner=owner))


def test_successful_booking_charges_the_deposit(rate_book: RateBook) -> None:
    service, _, repo, quote_id = _setup(rate_book)
    result = _checkout(service, quote_id, "test-approve", _key())
    assert result.status == "confirmed"
    assert result.booking_ref
    assert result.booking_ref.startswith("B-")
    attempt = next(iter(repo.rows.values()))
    assert attempt.amount_usd == Decimal(532)  # 25% deposit of USD 2,125
    assert attempt.payments_taken == 1


def test_declined_payment_takes_nothing_and_offers_a_way_forward(rate_book: RateBook) -> None:
    service, _, repo, quote_id = _setup(rate_book)
    result = _checkout(service, quote_id, "test-decline", _key())
    assert result.status == "declined"
    assert result.retry_allowed is True
    assert "No money was taken" in result.message
    assert next(iter(repo.rows.values())).payments_taken == 0


def test_booking_failure_after_payment_retries_without_second_charge(rate_book: RateBook) -> None:
    service, store, repo, quote_id = _setup(rate_book)
    key = _key()
    first = _checkout(service, quote_id, "test-booking-fails", key)
    assert first.status == "booking_failed"
    assert first.retry_allowed is True
    assert "won't be charged twice" in first.message
    assert any(e.kind == "booking_help" and e.staff_flag for e in store.enquiries.values())
    retry = _checkout(service, quote_id, "test-booking-fails", key)
    assert retry.status == "confirmed"
    attempt = next(iter(repo.rows.values()))
    assert attempt.payments_taken == 1
    assert attempt.booking_attempts == 2


def test_repeat_and_new_key_never_book_twice(rate_book: RateBook) -> None:
    service, _, repo, quote_id = _setup(rate_book)
    key = _key()
    first = _checkout(service, quote_id, "test-approve", key)
    again = _checkout(service, quote_id, "test-approve", key)
    other_key = _checkout(service, quote_id, "test-approve", _key())
    assert first.booking_ref == again.booking_ref == other_key.booking_ref
    assert sum(r.payments_taken for r in repo.rows.values()) == 1


def test_someone_elses_quote_is_not_found(rate_book: RateBook) -> None:
    service, _, repo, quote_id = _setup(rate_book)
    result = _checkout(service, quote_id, "test-approve", _key(), owner="o-intruder")
    assert result.status == "not_found"
    assert not repo.rows


def test_changed_price_requires_confirmation(rate_book: RateBook) -> None:
    service, store, repo, quote_id = _setup(rate_book)
    cheaper = rate_book.settings.model_copy(update={"multi_day_tour_margin": Decimal("0.20")})
    service = replace(service, pricing_settings=cheaper)
    result = _checkout(service, quote_id, "test-approve", _key())
    assert result.status == "price_changed"
    assert result.new_quote_id
    assert result.new_quote_id != quote_id
    assert result.new_quote_id in store.quotes
    assert not repo.rows  # nothing charged at the old price


@pytest.mark.parametrize(
    "contact",
    [
        {"name": "", "email": "a@b.co"},
        {"name": "X", "email": "not-an-email"},
        {"name": "X" * 101, "email": "a@b.co"},
        {"name": "X", "email": "a@b.co", "phone": "call me maybe"},
    ],
)
def test_contact_details_are_validated(contact: dict[str, str]) -> None:
    with pytest.raises(ValueError):
        Contact(**contact)


def test_confirmed_booking_marks_the_quote_enquiry_won_for_staff(rate_book: RateBook) -> None:
    service, store, _, quote_id = _setup(rate_book)
    result = _checkout(service, quote_id, "test-approve", _key())
    enquiry_id = asyncio.run(store.quote_enquiry_id(quote_id))
    assert enquiry_id is not None
    enquiry = store.enquiries[enquiry_id]
    assert enquiry.status == "won"
    assert result.booking_ref in enquiry.notes[-1].body
    assert "traveller@example.org" not in enquiry.notes[-1].body  # no contact details in notes


def test_declined_payment_leaves_the_enquiry_open(rate_book: RateBook) -> None:
    service, store, _, quote_id = _setup(rate_book)
    _checkout(service, quote_id, "test-decline", _key())
    enquiry_id = asyncio.run(store.quote_enquiry_id(quote_id))
    assert enquiry_id is not None
    assert store.enquiries[enquiry_id].status == "new"


def test_booking_failure_then_a_new_key_never_charges_again(rate_book: RateBook) -> None:
    # The review's probe: paid-but-booking-failed, then the browser sends a fresh key.
    service, _, repo, quote_id = _setup(rate_book)
    first = _checkout(service, quote_id, "test-booking-fails", _key())
    assert first.status == "booking_failed"
    retry = _checkout(service, quote_id, "test-approve", _key())
    assert retry.status == "confirmed"
    assert len(repo.rows) == 1  # the open attempt was resumed, not a second one created
    attempt = next(iter(repo.rows.values()))
    assert attempt.payments_taken == 1
    assert attempt.booking_attempts == 2


def test_a_declined_payment_frees_the_quote_for_a_new_attempt(rate_book: RateBook) -> None:
    service, _, repo, quote_id = _setup(rate_book)
    key = _key()
    assert _checkout(service, quote_id, "test-decline", key).status == "declined"
    assert _checkout(service, quote_id, "test-approve", key).status == "declined"  # same key
    assert _checkout(service, quote_id, "test-approve", _key()).status == "confirmed"
    assert sorted(r.payment_state for r in repo.rows.values()) == ["declined", "paid"]
    assert sum(r.payments_taken for r in repo.rows.values()) == 1


def test_a_key_used_for_another_quote_is_not_found(rate_book: RateBook) -> None:
    service, store, _, quote_id = _setup(rate_book)
    other = asyncio.run(
        store.save_quote(thread_ref=OWNER, quote=store.quotes[quote_id].quote, trace_id=None)
    )
    key = _key()
    assert _checkout(service, quote_id, "test-approve", key).status == "confirmed"
    assert _checkout(service, other.quote_id, "test-approve", key).status == "not_found"


class _InterleavingRepo(InMemoryCheckoutRepo):
    """Yields to the event loop before every call, so concurrent requests interleave
    between their checks and their writes, as they would against a database."""

    async def by_key(self, key: str) -> Any:
        await asyncio.sleep(0)
        return await super().by_key(key)

    async def get(self, checkout_id: str) -> Any:
        await asyncio.sleep(0)
        return await super().get(checkout_id)

    async def confirmed_for_quote(self, quote_id: str) -> Any:
        await asyncio.sleep(0)
        return await super().confirmed_for_quote(quote_id)

    async def open_attempt_for_quote(self, quote_id: str) -> Any:
        await asyncio.sleep(0)
        return await super().open_attempt_for_quote(quote_id)

    async def create(self, attempt: Any, contact: Contact) -> Any:
        await asyncio.sleep(0)
        return await super().create(attempt, contact)

    async def update(self, attempt: Any, *, expected: Any) -> Any:
        await asyncio.sleep(0)
        return await super().update(attempt, expected=expected)


@pytest.mark.parametrize("same_key", [True, False])
def test_concurrent_requests_take_one_payment(rate_book: RateBook, same_key: bool) -> None:
    service, store, _, quote_id = _setup(rate_book)
    repo = _InterleavingRepo()
    service = replace(service, repo=repo)
    key = _key()

    async def burst() -> list[Any]:
        requests = [
            CheckoutRequest(
                quote_id=quote_id,
                contact=CONTACT,
                method="test-approve",
                idempotency_key=key if same_key else _key(),
            )
            for _ in range(5)
        ]
        return await asyncio.gather(*(service.checkout(r, owner=OWNER) for r in requests))

    results = asyncio.run(burst())
    assert {r.status for r in results} == {"confirmed"}
    assert len({r.booking_ref for r in results}) == 1
    assert len(repo.rows) == 1
    assert sum(r.payments_taken for r in repo.rows.values()) == 1
    enquiry_id = asyncio.run(store.quote_enquiry_id(quote_id))
    assert enquiry_id is not None
    assert len(store.enquiries[enquiry_id].notes) == 1  # booked once, noted once


def test_concurrent_retries_after_a_booking_failure_book_once(rate_book: RateBook) -> None:
    service, store, _, quote_id = _setup(rate_book)
    repo = _InterleavingRepo()
    service = replace(service, repo=repo)
    first = _checkout(service, quote_id, "test-booking-fails", _key())
    assert first.status == "booking_failed"

    async def burst() -> list[Any]:
        return await asyncio.gather(
            *(
                service.checkout(
                    CheckoutRequest(
                        quote_id=quote_id,
                        contact=CONTACT,
                        method="test-approve",
                        idempotency_key=_key(),
                    ),
                    owner=OWNER,
                )
                for _ in range(4)
            )
        )

    results = asyncio.run(burst())
    assert {r.status for r in results} == {"confirmed"}
    attempt = next(iter(repo.rows.values()))
    assert attempt.payments_taken == 1
    assert attempt.booking_attempts == 2
    flagged = [e for e in store.enquiries.values() if e.reason == "booking_failed_after_payment"]
    assert len(flagged) == 1


def test_a_tour_withdrawn_after_quoting_is_not_charged(rate_book: RateBook) -> None:
    service, store, repo, quote_id = _setup(rate_book)
    service = replace(service, is_public_tour=lambda _tour_id: False)
    result = _checkout(service, quote_id, "test-approve", _key())
    assert result.status == "unavailable"
    assert not repo.rows
    reasons = [e.reason for e in store.enquiries.values() if e.staff_flag]
    assert reasons == ["revalidation:tour_withdrawn"]


def test_a_successful_retry_closes_the_booking_failed_flag(rate_book: RateBook) -> None:
    service, store, _, quote_id = _setup(rate_book)
    key = _key()
    assert _checkout(service, quote_id, "test-booking-fails", key).status == "booking_failed"
    flag = next(e for e in store.enquiries.values() if e.reason == "booking_failed_after_payment")
    assert flag.status == "new"
    retry = _checkout(service, quote_id, "test-booking-fails", key)
    assert retry.status == "confirmed"
    closed = store.enquiries[flag.enquiry_id]
    assert closed.status == "won"
    assert len(closed.notes) == 1
    assert retry.booking_ref is not None
    assert retry.booking_ref in closed.notes[0].body
    # A repeated request for the confirmed booking adds nothing more.
    _checkout(service, quote_id, "test-booking-fails", key)
    assert len(store.enquiries[flag.enquiry_id].notes) == 1
