"""Consent-aware "you might also like" suggestions (bonus).

Without browsing consent, suggestions come only from published tour relationships:
tours that share destinations with the tour just quoted, or with destinations the
traveller named themselves (volunteered preferences are not browsing).

With consent, the tours this browser has looked at also count: shared destinations and
the same category as those tours raise a candidate. Withdrawing consent deletes the
history (``VisitorStore.set_consent``), so suggestions return to tour links alone.

Deterministic and explainable: each suggestion records its basis, and the reply says
which basis was used. No model is involved and no price is shown.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from app.content.catalogue import Catalogue
from app.content.models import DocType, Document

Basis = Literal["shared_destinations", "your_browsing"]
MAX_SUGGESTIONS = 2
_LINK_WEIGHT = 2.0
_PREFERENCE_WEIGHT = 1.0
_BROWSING_DESTINATION_WEIGHT = 1.0
_BROWSING_CATEGORY_WEIGHT = 0.5


@dataclass(frozen=True)
class Suggestion:
    tour_id: str
    basis: Basis
    score: float


def suggest_related(
    catalogue: Catalogue,
    anchor_tour_id: str,
    *,
    preferred_destinations: tuple[str, ...] = (),
    browsing: tuple[str, ...] | None = None,
    limit: int = MAX_SUGGESTIONS,
) -> list[Suggestion]:
    """Rank published tours related to ``anchor_tour_id``.

    ``browsing`` is None when the visitor has not consented; it is then never read.
    """
    anchor = catalogue.public_document(anchor_tour_id)
    if anchor is None:
        return []
    viewed = _viewed_docs(catalogue, browsing or (), exclude=anchor_tour_id)
    seen = {anchor_tour_id, *(d.doc_id for d in viewed)}
    scored: list[Suggestion] = []
    for tour in catalogue.public_documents(DocType.TOUR):
        if tour.doc_id in seen:
            continue
        link = _LINK_WEIGHT * len(set(tour.destinations) & set(anchor.destinations))
        link += _PREFERENCE_WEIGHT * len(set(tour.destinations) & set(preferred_destinations))
        personal = _browsing_score(tour, viewed) if browsing is not None else 0.0
        if link + personal <= 0:
            continue
        # Any browsing contribution is disclosed, even when shared places also count.
        basis: Basis = "your_browsing" if personal > 0 else "shared_destinations"
        scored.append(Suggestion(tour.doc_id, basis, link + personal))
    scored.sort(key=lambda s: (-s.score, s.tour_id))
    return scored[:limit]


def _viewed_docs(
    catalogue: Catalogue, browsing: tuple[str, ...], *, exclude: str
) -> list[Document]:
    docs = []
    for tour_id in browsing:
        doc = catalogue.public_document(tour_id)
        if doc is not None and doc.type is DocType.TOUR and tour_id != exclude:
            docs.append(doc)
    return docs


def _browsing_score(tour: Document, viewed: list[Document]) -> float:
    score = 0.0
    for doc in viewed:
        score += _BROWSING_DESTINATION_WEIGHT * len(set(tour.destinations) & set(doc.destinations))
        if tour.category and tour.category == doc.category:
            score += _BROWSING_CATEGORY_WEIGHT
    return score


def explain(suggestions: list[Suggestion]) -> str:
    """One honest sentence about why these tours are shown."""
    if any(s.basis == "your_browsing" for s in suggestions):
        return "Based on tours you've looked at here and the places they visit, you might like:"
    return "Related tours that visit some of the same places:"
