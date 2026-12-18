"""Content documents and the sections Mira may cite."""

from __future__ import annotations

from datetime import date
from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class DocType(StrEnum):
    TOUR = "tour"
    DESTINATION = "destination"
    POLICY = "policy"
    FAQ = "faq"
    PAGE = "page"


class ContentIssueCode(StrEnum):
    HIDDEN_COMMENT_REMOVED = "hidden_comment_removed"
    INSTRUCTION_LIKE_TEXT_REMOVED = "instruction_like_text_removed"
    TEASER_PRICE_REMOVED = "teaser_price_removed"
    SUPERSEDED_TEXT_REMOVED = "superseded_text_removed"
    CONFLICTING_CLAIM_REMOVED = "conflicting_claim_removed"
    DRAFT_EXCLUDED = "draft_excluded"
    EXPIRED_OFFER_EXCLUDED = "expired_offer_excluded"
    MALFORMED_DOCUMENT = "malformed_document"
    OFFER_REMOVED = "offer_removed"
    DURATION_CONFLICT = "duration_conflict"


class ContentIssue(_Frozen):
    code: ContentIssueCode
    doc_id: str
    message: str


class DayDetails(_Frozen):
    number: int
    title: str
    meals: str | None = None
    accommodation: str | None = None
    entrance: str | None = None
    other: str | None = None


class Section(_Frozen):
    section_id: str  # stable citation id, e.g. "P02#day-and-city-tours"
    doc_id: str
    doc_title: str
    doc_type: DocType
    heading: str
    text: str
    is_anecdote: bool = False
    day: DayDetails | None = None


class Document(_Frozen):
    doc_id: str
    type: DocType
    title: str
    status: str
    last_updated: date
    source_path: str
    category: str | None = None
    duration: str | None = None
    start: str | None = None
    destinations: tuple[str, ...] = ()
    hotels: tuple[str, ...] = ()
    sections: tuple[Section, ...] = ()
    is_public: bool
    exclusion_reason: str | None = None


class SearchHit(_Frozen):
    doc_id: str
    section_id: str
    score: float
    section: Section
