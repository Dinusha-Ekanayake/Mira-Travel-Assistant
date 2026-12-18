"""Studio publishing never overwrites a live page someone else changed after the draft
was started, and warns about costing rows that are not launched or disagree with the page."""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from pathlib import Path
from typing import Any, TypeVar

import pytest

from app.content.catalogue import Catalogue, load_catalogue
from app.content.models import ContentIssueCode
from app.rates.models import RateBook
from app.security.staff import make_user
from app.studio.models import Revision, RevisionStatus
from app.studio.repo import ANY_LIVE, InMemoryStudioRepo, LiveRevisionChangedError
from app.studio.service import ConflictError, StudioService
from tests.unit.test_studio import NEW_TOUR

pytestmark = pytest.mark.dataset
T = TypeVar("T")

AUTHOR_A = make_user("agent", "agent", "a-pass")
AUTHOR_B = make_user("agent2", "agent", "b-pass")
APPROVER = make_user("approver", "approver", "c-pass")


def run[T](coro: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coro)


@pytest.fixture
def catalogue(dataset_root: Path) -> Catalogue:
    return load_catalogue(dataset_root / "content")


@pytest.fixture
def repo() -> InMemoryStudioRepo:
    return InMemoryStudioRepo()


@pytest.fixture
def studio(
    dataset_root: Path, catalogue: Catalogue, rate_book: RateBook, repo: InMemoryStudioRepo
) -> StudioService:
    return StudioService(
        catalogue=catalogue, content_root=dataset_root / "content", rate_book=rate_book, repo=repo
    )


def _submitted(studio: StudioService, author: Any, markdown: str, doc_id: str | None) -> Revision:
    rev = run(studio.create_draft(author, markdown, doc_id=doc_id))
    return run(studio.submit(author, rev.revision_id))


def _text(catalogue: Catalogue, doc_id: str) -> str:
    doc = catalogue.public_document(doc_id)
    assert doc is not None
    return " ".join(s.text for s in doc.sections)


def test_second_new_page_with_the_same_id_cannot_publish_over_the_first(
    studio: StudioService, catalogue: Catalogue
) -> None:
    """Regression: B's T17 draft was published over A's approved T17."""
    a = _submitted(studio, AUTHOR_A, NEW_TOUR, None)
    b_text = NEW_TOUR.replace("Paddle the calm", "Kayak across the")
    b = _submitted(studio, AUTHOR_B, b_text, None)
    assert a.base_revision_id is None
    assert b.base_revision_id is None
    run(studio.approve(APPROVER, a.revision_id, None))
    with pytest.raises(ConflictError, match="published by someone else"):
        run(studio.approve(APPROVER, b.revision_id, None))
    assert "Paddle the calm" in _text(catalogue, "T17")
    assert run(studio.revision(b.revision_id)).status is RevisionStatus.IN_REVIEW
    run(studio.reject(APPROVER, b.revision_id, "T17 exists now"))


def test_parallel_edits_of_a_shipped_page_do_not_lose_work(
    studio: StudioService, catalogue: Catalogue
) -> None:
    shipped = run(studio.live_markdown("D01"))
    a = _submitted(studio, AUTHOR_A, shipped + "\nA paragraph from A.\n", "D01")
    b = _submitted(studio, AUTHOR_B, shipped + "\nA paragraph from B.\n", "D01")
    run(studio.approve(APPROVER, a.revision_id, None))
    with pytest.raises(ConflictError, match="live page changed"):
        run(studio.approve(APPROVER, b.revision_id, None))
    assert "paragraph from A" in _text(catalogue, "D01")
    # B starts again from the live page (which now has A's change), and that publishes.
    rebased = run(studio.live_markdown("D01")) + "\nA paragraph from B.\n"
    again = _submitted(studio, AUTHOR_B, rebased, "D01")
    assert again.base_revision_id == a.revision_id
    run(studio.approve(APPROVER, again.revision_id, None))
    text = _text(catalogue, "D01")
    assert "paragraph from A" in text
    assert "paragraph from B" in text


def test_parallel_edits_of_a_studio_page(studio: StudioService) -> None:
    v1 = _submitted(studio, AUTHOR_A, NEW_TOUR, None)
    run(studio.approve(APPROVER, v1.revision_id, None))
    a = _submitted(studio, AUTHOR_A, NEW_TOUR.replace("at sunrise", "at dawn"), "T17")
    b = _submitted(studio, AUTHOR_B, NEW_TOUR.replace("at sunrise", "at dusk"), "T17")
    assert a.base_revision_id == b.base_revision_id == v1.revision_id
    run(studio.approve(APPROVER, b.revision_id, None))
    with pytest.raises(ConflictError):
        run(studio.approve(APPROVER, a.revision_id, None))


def test_edit_based_on_the_shipped_file_publishes_after_a_restore(
    studio: StudioService, catalogue: Catalogue
) -> None:
    """Restoring the shipped file makes it live again, so an edit based on it is current."""
    shipped = run(studio.live_markdown("D01"))
    a = _submitted(studio, AUTHOR_A, shipped + "\nA paragraph from A.\n", "D01")
    b = _submitted(studio, AUTHOR_B, shipped + "\nA paragraph from B.\n", "D01")
    run(studio.approve(APPROVER, a.revision_id, None))
    run(studio.rollback(APPROVER, "D01", None))
    run(studio.approve(APPROVER, b.revision_id, None))
    assert "paragraph from B" in _text(catalogue, "D01")


def test_rollback_records_the_revision_it_replaced(studio: StudioService) -> None:
    v1 = _submitted(studio, AUTHOR_A, NEW_TOUR, None)
    run(studio.approve(APPROVER, v1.revision_id, None))
    v2 = _submitted(studio, AUTHOR_A, NEW_TOUR.replace("at sunrise", "at dusk"), "T17")
    run(studio.approve(APPROVER, v2.revision_id, None))
    restored = run(studio.rollback(APPROVER, "T17", v1.revision_id))
    assert restored is not None
    assert restored.base_revision_id == v2.revision_id


def test_in_memory_make_live_checks_the_live_revision(repo: InMemoryStudioRepo) -> None:
    from datetime import UTC, datetime

    from app.studio.models import CheckReport

    def rev(rid: str, version: int) -> Revision:
        return Revision(
            revision_id=rid,
            doc_id="T17",
            version=version,
            status=RevisionStatus.PUBLISHED,
            markdown="x",
            checks=CheckReport(),
            created_by="a",
            created_at=datetime.now(UTC),
        )

    run(repo.make_live(rev("R-1", 1), expected=None, expected_live=None))
    with pytest.raises(LiveRevisionChangedError):
        run(repo.make_live(rev("R-2", 2), expected=None, expected_live=None))
    run(repo.make_live(rev("R-2", 2), expected=None, expected_live="R-1"))
    run(repo.make_live(rev("R-3", 3), expected=None, expected_live=ANY_LIVE))
    assert [r.revision_id for r in run(repo.live())] == ["R-3"]


# Warnings ------------------------------------------------------------------------------


def _warnings(studio: StudioService, doc_id: str) -> dict[str, str]:
    text = run(studio.live_markdown(doc_id))
    rev = run(studio.create_draft(AUTHOR_A, text, doc_id=doc_id))
    return {f.code: f.message for f in rev.checks.findings if f.severity == "warn"}


def test_publishing_t15_warns_that_its_costing_row_is_not_launched(studio: StudioService) -> None:
    warnings = _warnings(studio, "T15")
    assert "costing_not_launched" in warnings
    assert "not launched yet" in warnings["costing_not_launched"]
    assert "Tours!K15" in warnings["costing_not_launched"]


def test_t06_edit_warns_about_the_duration_conflict(studio: StudioService) -> None:
    warnings = _warnings(studio, "T06")
    assert "duration_conflict" in warnings
    assert "1 night / 2 days" in warnings["duration_conflict"]
    fixed = run(studio.live_markdown("T06")).replace("1 night / 2 days", "1 day")
    rev = run(studio.create_draft(AUTHOR_A, fixed, doc_id="T06"))
    assert "duration_conflict" not in {f.code for f in rev.checks.findings}


def test_rebuild_reports_duration_conflicts_until_fixed(
    studio: StudioService, catalogue: Catalogue, rate_book: RateBook
) -> None:
    run(studio.rebuild())
    codes = {(i.code, i.doc_id) for i in catalogue.issues}
    assert (ContentIssueCode.DURATION_CONFLICT, "T06") in codes
    fixed = run(studio.live_markdown("T06")).replace("1 night / 2 days", "1 day")
    fixed = fixed.replace('teaser_price: "From USD 55 per person"\n', "")
    rev = _submitted(studio, AUTHOR_A, fixed, "T06")
    run(studio.approve(APPROVER, rev.revision_id, None))
    assert catalogue.duration_conflict("T06", rate_book) is None
    assert all(i.code is not ContentIssueCode.DURATION_CONFLICT for i in catalogue.issues)
