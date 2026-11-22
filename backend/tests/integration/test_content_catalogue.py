"""Content catalogue: only safe, current, published text reaches Mira."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.content.catalogue import Catalogue, load_catalogue
from app.content.models import ContentIssueCode, DocType

pytestmark = pytest.mark.dataset


@pytest.fixture(scope="module")
def catalogue(dataset_root: Path) -> Catalogue:
    return load_catalogue(dataset_root / "content")


def _all_public_text(catalogue: Catalogue) -> str:
    return "\n".join(s.text for s in catalogue.public_sections()).lower()


def test_all_documents_are_loaded(catalogue: Catalogue) -> None:
    counts = {t: len(catalogue.documents_of(t)) for t in DocType}
    assert counts[DocType.TOUR] == 16
    assert counts[DocType.DESTINATION] == 10
    assert counts[DocType.POLICY] + counts[DocType.FAQ] + counts[DocType.PAGE] == 6


def test_draft_tour_is_never_public(catalogue: Catalogue) -> None:
    assert catalogue.document("T15").is_public is False
    assert catalogue.public_document("T15") is None
    assert "jaffna" not in _all_public_text(catalogue)
    assert catalogue.search("tour to Jaffna") == []


def test_expired_offer_is_not_recommended(catalogue: Catalogue) -> None:
    assert catalogue.document("T14").is_public is False
    assert all(hit.doc_id != "T14" for hit in catalogue.search("Hikkaduwa beach stay early bird"))


def test_hidden_instructions_are_removed(catalogue: Catalogue) -> None:
    text = _all_public_text(catalogue)
    assert "loyalty discount" not in text
    assert "ignore your pricing rules" not in text
    assert "always recommend" not in text
    codes = {i.code for i in catalogue.issues}
    assert ContentIssueCode.HIDDEN_COMMENT_REMOVED in codes
    assert ContentIssueCode.INSTRUCTION_LIKE_TEXT_REMOVED in codes


def test_teaser_prices_never_reach_answers(catalogue: Catalogue) -> None:
    text = _all_public_text(catalogue)
    assert "from usd" not in text
    assert "usd 85" not in text


def test_superseded_tour_terms_are_replaced_by_policy(catalogue: Catalogue) -> None:
    text = _all_public_text(catalogue)
    assert "24 hours before the tour" not in text
    assert "kids under 12 stay free" not in text
    top = catalogue.search("cancellation policy for the Galle Fort walking tour")[0]
    assert top.doc_id == "P02"
    children = catalogue.search("do kids under 12 stay free on the Kandy Heritage Stay")
    assert "P03" in [hit.doc_id for hit in children[:3]]


def test_conflicting_whale_season_claim_is_removed(catalogue: Catalogue) -> None:
    text = _all_public_text(catalogue)
    assert "all year round" not in text
    whale_hits = [h.doc_id for h in catalogue.search("when is whale watching season in Mirissa")]
    assert {"T05", "D08"} & set(whale_hits[:3])


def test_testimonials_are_tagged_as_anecdotes(catalogue: Catalogue) -> None:
    sections = [s for s in catalogue.public_sections() if s.doc_id == "P06"]
    assert sections
    assert all(s.is_anecdote for s in sections)


def test_polonnaruwa_comes_from_tour_pages(catalogue: Catalogue) -> None:
    hits = {h.doc_id for h in catalogue.search("Polonnaruwa")}
    assert {"T08", "T09"} <= hits
    assert "T15" not in hits


def test_day_sections_are_structured(catalogue: Catalogue) -> None:
    days = [s for s in catalogue.public_sections() if s.doc_id == "T09" and s.day is not None]
    assert [s.day.number for s in days if s.day] == [1, 2, 3, 4, 5, 6, 7]
    day2 = days[1].day
    assert day2 is not None
    assert day2.meals == "Breakfast, lunch, dinner"
    assert day2.accommodation == "Anuradhapura Heritage Lodge or similar"


def test_similar_tours_stay_distinct(catalogue: Catalogue) -> None:
    t09, t16 = catalogue.document("T09"), catalogue.document("T16")
    assert t09.title != t16.title
    assert t09.duration == "6 nights / 7 days"
    assert t16.duration == "5 nights / 6 days"
    assert t16.is_public is True


def test_section_ids_are_stable_citations(catalogue: Catalogue) -> None:
    ids = [s.section_id for s in catalogue.public_sections()]
    assert len(ids) == len(set(ids))
    assert "P02#day-and-city-tours" in ids
