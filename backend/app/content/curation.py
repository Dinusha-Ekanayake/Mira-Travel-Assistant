"""Deterministic curation rules applied before any text is indexed.

Each rule exists because of a specific problem in the supplied content; see
docs/decisions.md. Removed text is reported as a content issue for staff.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.content.models import ContentIssueCode, DocType


def strip_hidden_comments(text: str) -> tuple[str, bool]:
    """Remove HTML comments in linear time; an unclosed one runs to the end of the text.

    A regex such as ``<!--.*?-->`` rescans the rest of the text from every unclosed
    opener, which is quadratic on adversarial input.
    """
    parts: list[str] = []
    position, found = 0, False
    while (start := text.find("<!--", position)) != -1:
        found = True
        parts.append(text[position:start])
        end = text.find("-->", start + 4)
        if end == -1:
            return "".join(parts), True
        position = end + 3
    parts.append(text[position:])
    return "".join(parts), found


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
        # A whole line that mentions kids/children and "stay free". Two lookaheads from the
        # line start keep this linear; "kids ... stay free" as one pattern rescanned a long
        # line from every position (quadratic on adversarial input).
        re.compile(
            r"^(?=[^\n]*\b(?:kids|children)\b)(?=[^\n]*\bstay free\b)[^\n]*",
            re.IGNORECASE | re.MULTILINE,
        ),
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
