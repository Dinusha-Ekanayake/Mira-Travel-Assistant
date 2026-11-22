"""The published content catalogue Mira answers from."""

from __future__ import annotations

from pathlib import Path

from app.content.models import ContentIssue, DocType, Document, SearchHit, Section
from app.content.parser import ContentParseError, _Issues, parse_document
from app.content.search import SectionIndex

CONTENT_FOLDERS = ("tours", "destinations", "policies")


class Catalogue:
    def __init__(self, documents: list[Document], issues: list[ContentIssue]) -> None:
        self._documents = {d.doc_id: d for d in documents}
        if len(self._documents) != len(documents):
            raise ContentParseError("duplicate document ids in content")
        self.issues = tuple(issues)
        self._index = SectionIndex(self.public_sections())

    def document(self, doc_id: str) -> Document:
        """Any document, public or not (staff and audit use)."""
        return self._documents[doc_id]

    def public_document(self, doc_id: str) -> Document | None:
        doc = self._documents.get(doc_id)
        return doc if doc is not None and doc.is_public else None

    def documents_of(self, doc_type: DocType) -> list[Document]:
        return [d for d in self._documents.values() if d.type is doc_type]

    def public_documents(self, doc_type: DocType | None = None) -> list[Document]:
        return [
            d
            for d in self._documents.values()
            if d.is_public and (doc_type is None or d.type is doc_type)
        ]

    def public_sections(self) -> list[Section]:
        return [s for d in self._documents.values() if d.is_public for s in d.sections]

    def section(self, section_id: str) -> Section | None:
        """A public section by citation id; None if missing or not public."""
        doc = self.public_document(section_id.split("#", 1)[0])
        if doc is None:
            return None
        return next((s for s in doc.sections if s.section_id == section_id), None)

    def search(
        self, query: str, *, limit: int = 8, include_anecdotes: bool = False
    ) -> list[SearchHit]:
        return self._index.search(query, limit=limit, include_anecdotes=include_anecdotes)


def load_catalogue(content_root: Path) -> Catalogue:
    issues = _Issues()
    documents = []
    for folder in CONTENT_FOLDERS:
        for path in sorted((content_root / folder).glob("*.md")):
            documents.append(parse_document(path, content_root, issues))
    return Catalogue(documents, issues.items)
