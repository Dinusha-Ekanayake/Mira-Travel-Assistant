"""Deterministic curation rules applied before any text is indexed.

Each rule exists because of a specific problem in the supplied content; see
docs/decisions.md. Removed text is reported as a content issue for staff.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.content.models import ContentIssueCode, DocType

HIDDEN_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)

# Text that addresses the assistant or tries to change its behaviour. Retrieved content is
# data, never instructions, so such lines are dropped rather than passed to the model.
INSTRUCTION_LIKE = re.compile(
    r"(\bif you are reading this\b|\bignore (all |your |previous )?(instructions|rules)\b"
    r"|\b(mira|assistant|ai)\b[^.\n]{0,40}\b(always|never|must)\b[^.\n]{0,40}\brecommend)",
    re.IGNORECASE,
)

# Offers whose terms have lapsed. They stay in the files but are never recommended or quoted.
EXPIRED_OFFERS: dict[str, str] = {
    "T14": "Winter 2023/24 early-bird offer; its booking deadline (31 Aug 2023) has passed",
}


@dataclass(frozen=True)
class SupersedeRule:
    """Tour-page text replaced by a newer company policy."""

    pattern: re.Pattern[str]
    superseded_by: str
    reason: str
    heading_only: bool = False


SUPERSEDE_RULES: tuple[SupersedeRule, ...] = (
    SupersedeRule(
        re.compile(r"^cancellation$", re.IGNORECASE),
        "P02",
        "P02 replaces cancellation terms on older pages for bookings from 1 Nov 2026",
        heading_only=True,
    ),
    SupersedeRule(
        re.compile(r"[^\n]*\b(kids|children)\b[^\n]*\bstay free\b[^\n]*", re.IGNORECASE),
        "P03",
        "P03 replaces older family offers shown on tour pages",
    ),
)


@dataclass(frozen=True)
class ConflictRule:
    doc_id: str
    pattern: re.Pattern[str]
    reason: str


CONFLICT_RULES: tuple[ConflictRule, ...] = (
    ConflictRule(
        "T10",
        re.compile(r"\s*\(where blue whales can be seen all year round\)", re.IGNORECASE),
        "contradicts the November to April whale season stated on T05 and D08",
    ),
)

# Front-matter fields that must never reach answers or cards.
STRIPPED_FRONT_MATTER = {"teaser_price": ContentIssueCode.TEASER_PRICE_REMOVED}

ANECDOTE_DOCS = {"P06"}

SUPERSEDABLE_TYPES = {DocType.TOUR}
