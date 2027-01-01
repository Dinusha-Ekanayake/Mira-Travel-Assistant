"""Deterministic curation rules applied before any text is indexed.

Each rule exists because of a specific problem in the supplied content; see
docs/decisions.md. Removed text is reported as a content issue for staff.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.content.models import ContentIssueCode, DocType
from app.content.rules import CANCELLATION_HEADING, STAY_FREE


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


# Offers whose terms have lapsed. They stay in the files but are never recommended or quoted.
EXPIRED_OFFERS: dict[str, str] = {
    "T14": "Winter 2023/24 early-bird offer; its booking deadline (31 Aug 2023) has passed",
}


@dataclass(frozen=True)
class SupersedeRule:
    """Text replaced by a newer company policy.

    ``doc_types`` limits the rule to some document types (None: every type). The policy
    page that owns the terms is never curated by its own rule.
    """

    pattern: re.Pattern[str]
    superseded_by: str
    reason: str
    heading_only: bool = False
    doc_types: frozenset[DocType] | None = None

    def applies_to(self, doc_id: str, doc_type: DocType) -> bool:
        if doc_id == self.superseded_by:
            return False
        return self.doc_types is None or doc_type in self.doc_types


SUPERSEDE_RULES: tuple[SupersedeRule, ...] = (
    SupersedeRule(
        CANCELLATION_HEADING,
        "P02",
        "P02 replaces cancellation terms on older pages for bookings from 1 Nov 2026",
        heading_only=True,
        doc_types=frozenset({DocType.TOUR}),
    ),
    SupersedeRule(
        STAY_FREE,
        "P03",
        "P03 replaces older family offers such as children staying free",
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


def strip_front_matter_fields(raw: str) -> str:
    """Drop the ``STRIPPED_FRONT_MATTER`` lines from a page's front matter block.

    Line based, so the rest of the page keeps its exact formatting. The content studio
    starts every edit of a shipped page from this text, so a field that is never shown
    (such as ``teaser_price``) does not block an otherwise unchanged draft.
    """
    lines = raw.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return raw
    kept = [lines[0]]
    for index, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            return "".join(kept + lines[index:])
        key = line.split(":", 1)[0].strip()
        if not line[:1].isspace() and key in STRIPPED_FRONT_MATTER:
            continue
        kept.append(line)
    return raw  # unterminated front matter: leave it for the parser to report


ANECDOTE_DOCS = {"P06"}
