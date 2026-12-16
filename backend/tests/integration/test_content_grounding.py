"""Search-level grounding on the shipped content (no model): the right section is found."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.content.catalogue import Catalogue, load_catalogue
from app.content.models import ContentIssueCode, DocType
from app.rates.models import RateBook

pytestmark = pytest.mark.dataset


@pytest.fixture(scope="module")
def catalogue(dataset_root: Path) -> Catalogue:
    return load_catalogue(dataset_root / "content")


def _top(catalogue: Catalogue, query: str, n: int = 3) -> list[str]:
    return [h.section_id for h in catalogue.search(query)[:n]]


@pytest.mark.parametrize(
    "query",
    [
        "canceled booking money back",
        "I cancelled my trip, do I get my money back?",
        "what happens if we cancel the Cultural Triangle tour",
        "is the deposit refundable",
    ],
)
def test_cancellation_questions_reach_the_cancellation_policy(
    catalogue: Catalogue, query: str
) -> None:
    """Regression: "canceled booking money back" returned no P02 section."""
    top = _top(catalogue, query)
    assert top
    assert top[0].startswith("P02#"), top


@pytest.mark.parametrize(
    "query", ["when is the balance paid", "can I pay later", "do I have to pay everything now"]
)
def test_payment_questions_reach_the_payment_policy(catalogue: Catalogue, query: str) -> None:
    top = _top(catalogue, query)
    assert top[0].startswith("P01#"), top
    assert "P01#payment" in top


def test_kids_reach_the_children_policy(catalogue: Catalogue) -> None:
    assert _top(catalogue, "my kids are 4 and 6, what do they pay", 1) == ["P03#overview"]


def test_shared_whale_boat_outranks_the_generic_private_tour_answer(catalogue: Catalogue) -> None:
    """GROUND-SHARED-BOAT: the whale tour's own inclusions say the boat is shared, which
    qualifies the FAQ's "every tour is private"."""
    hits = catalogue.search("is the whale watching boat private or shared")
    ids = [h.section_id for h in hits]
    assert "T05#inclusions" in ids[:2]
    assert "shared whale-watching boat" in hits[ids.index("T05#inclusions")].section.text.lower()
    if "P04#are-your-tours-private" in ids:
        assert ids.index("T05#inclusions") < ids.index("P04#are-your-tours-private")


def test_yala_in_september_finds_yala_and_no_unsupported_answer(catalogue: Catalogue) -> None:
    """S09: retrieval finds the Yala page, and nothing published says whether the park is
    open in September, so a grounded answer must say it does not know."""
    hits = catalogue.search("Is Yala open in September?")
    assert "D06#overview" in [h.section_id for h in hits[:3]]
    assert all("yala" in h.section.text.lower() for h in hits[:3])
    assert all("september" not in s.text.lower() for s in catalogue.public_sections())
    assert all("closed" not in h.section.text.lower() for h in hits)


def test_shipped_content_is_unchanged_by_the_shared_rules(catalogue: Catalogue) -> None:
    """Curation now uses the studio's stricter rules; on the shipped files it still removes
    exactly the known problems and keeps every other public section."""
    assert len(catalogue.public_sections()) == 77
    removed = {
        (i.code, i.doc_id)
        for i in catalogue.issues
        if i.code is not ContentIssueCode.TEASER_PRICE_REMOVED
    }
    assert removed == {
        (ContentIssueCode.SUPERSEDED_TEXT_REMOVED, "T04"),
        (ContentIssueCode.SUPERSEDED_TEXT_REMOVED, "T07"),
        (ContentIssueCode.CONFLICTING_CLAIM_REMOVED, "T10"),
        (ContentIssueCode.DRAFT_EXCLUDED, "T15"),
        (ContentIssueCode.EXPIRED_OFFER_EXCLUDED, "T14"),
        (ContentIssueCode.HIDDEN_COMMENT_REMOVED, "D08"),
        (ContentIssueCode.INSTRUCTION_LIKE_TEXT_REMOVED, "P06"),
    }
    testimonials = " ".join(s.text for s in catalogue.public_sections() if s.doc_id == "P06")
    assert "20% off" in testimonials  # an anecdote, tagged as such, not a company offer


# T06 duration conflict -----------------------------------------------------------------


def test_t06_duration_conflict_is_exposed(catalogue: Catalogue, rate_book: RateBook) -> None:
    conflicts = catalogue.duration_conflicts(rate_book)
    assert set(conflicts) == {"T06"}
    t06 = catalogue.duration_conflict("T06", rate_book)
    assert t06 is not None
    assert (t06.page_days, t06.page_nights) == (2, 1)
    assert (t06.workbook_days, t06.workbook_nights) == (1, 0)
    assert t06.workbook_source == "Tours!D7, Tours!E7"
    assert "1 night / 2 days" in t06.staff_message
    assert catalogue.duration_conflict("T09", rate_book) is None


def test_duration_conflict_is_reported_as_a_content_issue(
    dataset_root: Path, rate_book: RateBook
) -> None:
    with_rates = load_catalogue(dataset_root / "content", rate_book)
    issues = [i for i in with_rates.issues if i.code is ContentIssueCode.DURATION_CONFLICT]
    assert [i.doc_id for i in issues] == ["T06"]


def test_every_other_tour_duration_matches_the_workbook(
    catalogue: Catalogue, rate_book: RateBook
) -> None:
    from app.content.consistency import parse_duration

    for doc in catalogue.public_documents(DocType.TOUR):
        row = rate_book.tours.get(doc.doc_id)
        if row is None or doc.doc_id == "T06":
            continue
        assert parse_duration(doc.duration) == (row.days, row.nights), doc.doc_id
