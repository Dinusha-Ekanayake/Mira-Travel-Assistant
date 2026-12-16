"""The published content catalogue Mira answers from.

The catalogue is one immutable snapshot (documents, issues, search index). The content
studio publishes by building a complete new snapshot and swapping it in with a single
assignment, so a reader never sees a half-updated index and every holder of this object
(the agent graph, the MCP server, staff routes) sees the new version at once.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from app.content.consistency import DurationConflict, duration_conflicts, duration_issues
from app.content.models import ContentIssue, DocType, Document, SearchHit, Section
from app.content.parser import ContentIssueLog, ContentParseError, parse_document
from app.content.search import SectionIndex

if TYPE_CHECKING:
    from app.rates.models import RateBook

CONTENT_FOLDERS = ("tours", "destinations", "policies")


@dataclass(frozen=True)
class _Snapshot:
    documents: dict[str, Document]
    issues: tuple[ContentIssue, ...]
    index: SectionIndex


def _snapshot(documents: Iterable[Document], issues: Iterable[ContentIssue]) -> _Snapshot:
    docs = list(documents)
    by_id = {d.doc_id: d for d in docs}
    if len(by_id) != len(docs):
        raise ContentParseError("duplicate document ids in content")
    public = [s for d in by_id.values() if d.is_public for s in d.sections]
    return _Snapshot(by_id, tuple(issues), SectionIndex(public))


class Catalogue:
    def __init__(self, documents: list[Document], issues: list[ContentIssue]) -> None:
        self._state = _snapshot(documents, issues)

    def replace(self, documents: Iterable[Document], issues: Iterable[ContentIssue]) -> None:
        """Atomically switch to a new set of documents (studio publish and rollback)."""
        self._state = _snapshot(documents, issues)  # built fully before the swap

    @property
    def issues(self) -> tuple[ContentIssue, ...]:
        return self._state.issues

    def all_documents(self) -> list[Document]:
        return list(self._state.documents.values())

    def document(self, doc_id: str) -> Document:
        """Any document, public or not (staff and audit use)."""
        return self._state.documents[doc_id]

    def find_document(self, doc_id: str) -> Document | None:
        return self._state.documents.get(doc_id)

    def public_document(self, doc_id: str) -> Document | None:
        doc = self._state.documents.get(doc_id)
        return doc if doc is not None and doc.is_public else None

    def documents_of(self, doc_type: DocType) -> list[Document]:
        return [d for d in self._state.documents.values() if d.type is doc_type]

    def public_documents(self, doc_type: DocType | None = None) -> list[Document]:
        return [
            d
            for d in self._state.documents.values()
            if d.is_public and (doc_type is None or d.type is doc_type)
        ]

    def public_sections(self) -> list[Section]:
        return [s for d in self._state.documents.values() if d.is_public for s in d.sections]

    def section(self, section_id: str) -> Section | None:
        """A public section by citation id; None if missing or not public."""
        doc = self.public_document(section_id.split("#", 1)[0])
        if doc is None:
            return None
        return next((s for s in doc.sections if s.section_id == section_id), None)

    def search(
        self, query: str, *, limit: int = 8, include_anecdotes: bool = False
    ) -> list[SearchHit]:
        return self._state.index.search(query, limit=limit, include_anecdotes=include_anecdotes)

    def duration_conflicts(self, rate_book: RateBook) -> dict[str, DurationConflict]:
        """Public tour pages whose duration disagrees with the workbook, by tour id.

        Computed on the live snapshot, so a studio edit that fixes a page clears it.
        """
        return duration_conflicts(self._state.documents.values(), rate_book)

    def duration_conflict(self, tour_id: str, rate_book: RateBook) -> DurationConflict | None:
        """The known duration conflict for one public tour (for the agent to flag), or None."""
        return self.duration_conflicts(rate_book).get(tour_id)


def load_base_documents(content_root: Path) -> tuple[list[Document], list[ContentIssue]]:
    issues = ContentIssueLog()
    documents = []
    for folder in CONTENT_FOLDERS:
        for path in sorted((content_root / folder).glob("*.md")):
            documents.append(parse_document(path, content_root, issues))
    return documents, issues.items


def load_catalogue(content_root: Path, rate_book: RateBook | None = None) -> Catalogue:
    """Load the shipped content. With a rate book, page/workbook conflicts are reported too."""
    documents, issues = load_base_documents(content_root)
    if rate_book is not None:
        issues = [*issues, *duration_issues(duration_conflicts(documents, rate_book))]
    return Catalogue(documents, issues)
