"""Security review fixes outside the studio checks: M5, L1, L2 and rebuild robustness."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from app.booking.store import InMemoryQuoteStore
from app.clock import clock_for
from app.content.catalogue import load_catalogue
from app.mira_mcp import idempotency as idem
from app.mira_mcp.idempotency import IdempotencyConflictError, InMemoryIdempotencyStore
from app.mira_mcp.tools import MiraTools, ToolInputError, TripInput, WriteLimiter
from app.rates.models import RateBook
from app.studio.models import CheckReport, Revision, RevisionStatus
from app.studio.repo import InMemoryStudioRepo
from app.studio.service import StudioService
from tests.unit.test_studio import APPROVER, NEW_TOUR, _publish, run

pytestmark = pytest.mark.dataset


def _service(dataset_root: Path, rate_book: RateBook, repo: InMemoryStudioRepo) -> StudioService:
    return StudioService(
        catalogue=load_catalogue(dataset_root / "content"),
        content_root=dataset_root / "content",
        rate_book=rate_book,
        repo=repo,
    )


def test_a_second_process_picks_up_publish_and_withdrawal(
    dataset_root: Path, rate_book: RateBook
) -> None:
    # M5: two processes (website API and MCP server) share one database.
    shared = InMemoryStudioRepo()
    website, mcp = (
        _service(dataset_root, rate_book, shared),
        _service(dataset_root, rate_book, shared),
    )
    _publish(website, NEW_TOUR, None)
    assert mcp._catalogue.public_document("T17") is None  # not yet seen
    assert run(mcp.refresh_if_changed()) is True
    assert mcp._catalogue.public_document("T17") is not None
    assert run(mcp.refresh_if_changed()) is False  # nothing new: no rebuild
    run(website.rollback(APPROVER, "T17", None))
    assert run(mcp.refresh_if_changed()) is True
    assert mcp._catalogue.find_document("T17") is None


def test_an_unreadable_live_revision_does_not_stop_the_service(
    dataset_root: Path, rate_book: RateBook
) -> None:
    repo = InMemoryStudioRepo()
    broken = Revision(
        revision_id="R-00000000AA", doc_id="D01", version=1, status=RevisionStatus.PUBLISHED,
        markdown="no front matter at all", checks=CheckReport(), created_by="agent",
        created_at=datetime.now(UTC),
    )  # fmt: skip
    run(repo.insert(broken))
    service = _service(dataset_root, rate_book, repo)
    run(service.rebuild())  # logs and serves the shipped page instead
    assert service._catalogue.public_document("D01") is not None


@pytest.fixture
def tools(dataset_root: Path, rate_book: RateBook) -> MiraTools:
    return MiraTools(
        catalogue=load_catalogue(dataset_root / "content"),
        rate_book=rate_book,
        store=InMemoryQuoteStore(),
        idempotency=InMemoryIdempotencyStore(),
        clock=clock_for(date(2026, 11, 19)),
        limiter=WriteLimiter(max_writes=3, window_seconds=600),
    )


TRIP = TripInput(tour_id="T01", start_date=date(2027, 1, 10), adults=2)


def test_writes_are_rate_limited_per_caller_but_replays_are_free(tools: MiraTools) -> None:
    # L2
    run(tools.get_quote("a", TRIP))
    first = run(tools.create_enquiry("a", confirm=True, idempotency_key="key-000001", trip=TRIP))
    run(tools.get_quote("a", TRIP))
    with pytest.raises(ToolInputError, match="Too many"):
        run(tools.get_quote("a", TRIP))
    with pytest.raises(ToolInputError, match="Too many"):
        run(tools.create_enquiry("a", confirm=True, idempotency_key="key-000002", trip=TRIP))
    replay = run(tools.create_enquiry("a", confirm=True, idempotency_key="key-000001", trip=TRIP))
    assert replay.enquiry_reference == first.enquiry_reference  # a retry is never refused
    run(tools.get_quote("b", TRIP))  # another caller has its own allowance
    # The refused enquiry did not keep its key: it can be used once allowed again.
    assert ("a", "key-000002") not in tools._idempotency._rows  # type: ignore[attr-defined]


def test_a_stuck_reservation_can_be_reclaimed_after_a_while(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # L1: a call that died before finishing does not block its key forever.
    store = InMemoryIdempotencyStore()
    assert run(store.reserve("p", "k", "h")).is_new
    with pytest.raises(IdempotencyConflictError, match="still running"):
        run(store.reserve("p", "k", "h"))
    later = datetime.now(UTC) + idem.STALE_AFTER + timedelta(seconds=1)
    monkeypatch.setattr(idem, "datetime", _FixedNow(later))
    with pytest.raises(IdempotencyConflictError, match="different request"):
        run(store.reserve("p", "k", "other-hash"))  # only the same request may take over
    assert run(store.reserve("p", "k", "h")).is_new


def test_cancellation_keeps_the_key_reserved(tools: MiraTools) -> None:
    # L1: if the enquiry may already exist, a retry must not create a second one.
    async def cancelled(*_: object, **__: object) -> None:
        raise asyncio.CancelledError

    tools._new_enquiry = cancelled  # type: ignore[method-assign]
    with pytest.raises(asyncio.CancelledError):
        run(tools.create_enquiry("a", confirm=True, idempotency_key="key-cancel1", trip=TRIP))
    with pytest.raises(IdempotencyConflictError, match="still running"):
        run(tools.create_enquiry("a", confirm=True, idempotency_key="key-cancel1", trip=TRIP))


class _FixedNow:
    """Stands in for the ``datetime`` class inside the idempotency module."""

    def __init__(self, now: datetime) -> None:
        self._now = now

    def now(self, tz: object = None) -> datetime:
        return self._now
