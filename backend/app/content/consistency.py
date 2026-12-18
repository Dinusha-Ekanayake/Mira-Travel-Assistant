"""Cross-checks between published tour pages and the rate workbook.

A tour page and its costing row can disagree (T06's page says "1 night / 2 days" while the
workbook and itinerary describe a day tour). Neither source is changed: the disagreement
is reported to staff and exposed so the agent can flag it before a booking commitment.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from pydantic import BaseModel, ConfigDict

from app.content.models import ContentIssue, ContentIssueCode, DocType, Document
from app.rates.models import RateBook

_NIGHTS_DAYS = re.compile(
    r"^\s*(\d{1,2})\s+nights?\s*/\s*(\d{1,2})\s+days?\s*$|^\s*(\d{1,2})\s+days?\s*/\s*(\d{1,2})\s+nights?\s*$",
    re.IGNORECASE,
)
_ONE_DAY = re.compile(r"^\s*(?:1|one|half|full)[\s-]+day\s*$", re.IGNORECASE)


class DurationConflict(BaseModel):
    """A published tour page whose duration disagrees with its workbook costing row."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    tour_id: str
    page_duration: str  # as written in the page's front matter, e.g. "1 night / 2 days"
    page_days: int
    page_nights: int
    workbook_days: int
    workbook_nights: int
    workbook_source: str  # cells, e.g. "Tours!D7, Tours!E7"

    @property
    def staff_message(self) -> str:
        return (
            f"{self.tour_id} page says {self.page_duration!r} but the costing row "
            f"({self.workbook_source}) has {self.workbook_days} day(s) and "
            f"{self.workbook_nights} night(s); confirm before a booking commitment"
        )


def parse_duration(text: str | None) -> tuple[int, int] | None:
    """(days, nights) from front matter such as "6 nights / 7 days", "1 day" or "Half day".

    None when the text has another shape: then there is nothing to compare.
    """
    if not text:
        return None
    if match := _NIGHTS_DAYS.match(text):
        if match.group(1) is not None:
            return int(match.group(2)), int(match.group(1))
        return int(match.group(3)), int(match.group(4))
    if _ONE_DAY.match(text):
        return 1, 0
    return None


def duration_conflict(doc: Document, book: RateBook) -> DurationConflict | None:
    """The disagreement between one tour page and its costing row, if there is one."""
    row = book.tours.get(doc.doc_id)
    parsed = parse_duration(doc.duration)
    if doc.type is not DocType.TOUR or row is None or parsed is None or doc.duration is None:
        return None
    if parsed == (row.days, row.nights):
        return None
    cells = [row.provenance.get(k) for k in ("days", "nights")]
    return DurationConflict(
        tour_id=doc.doc_id,
        page_duration=doc.duration,
        page_days=parsed[0],
        page_nights=parsed[1],
        workbook_days=row.days,
        workbook_nights=row.nights,
        workbook_source=", ".join(c for c in cells if c) or doc.doc_id,
    )


def duration_conflicts(
    documents: Iterable[Document], book: RateBook
) -> dict[str, DurationConflict]:
    """Every public tour page whose duration disagrees with its workbook row, by tour id."""
    found = (duration_conflict(d, book) for d in documents if d.is_public)
    return {c.tour_id: c for c in found if c is not None}


def duration_issues(conflicts: dict[str, DurationConflict]) -> list[ContentIssue]:
    return [
        ContentIssue(
            code=ContentIssueCode.DURATION_CONFLICT, doc_id=c.tour_id, message=c.staff_message
        )
        for c in conflicts.values()
    ]
