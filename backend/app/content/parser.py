"""Markdown + YAML front matter parsing with curation applied."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from app.content.curation import (
    ANECDOTE_DOCS,
    CONFLICT_RULES,
    EXPIRED_OFFERS,
    STRIPPED_FRONT_MATTER,
    SUPERSEDE_RULES,
    strip_hidden_comments,
)
from app.content.models import (
    ContentIssue,
    ContentIssueCode,
    DayDetails,
    DocType,
    Document,
    Section,
)
from app.content.rules import OFFER, addresses_assistant, normalise

_FRONT_MATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n(.*)\Z", re.DOTALL)
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_DAY = re.compile(r"^Day\s+(\d+)\s*:\s*(.+)$", re.IGNORECASE)
_DAY_FIELD = re.compile(r"^-\s+\*\*(.+?):\*\*\s*(.+)$")
_DAY_FIELDS = {
    "meals": "meals",
    "accommodation": "accommodation",
    "entrance tickets included": "entrance",
    "other inclusions": "other",
}


class ContentParseError(ValueError):
    """A content file cannot be read safely."""


class _NoAliasLoader(yaml.SafeLoader):
    """Safe YAML without anchors or aliases.

    Aliases let a tiny document describe an exponentially large value ("billion laughs"),
    which then stalls whatever turns it into text. Content front matter never needs them.
    """

    def compose_node(self, parent: Any, index: Any) -> Any:
        if self.check_event(yaml.events.AliasEvent):
            raise ContentParseError("front matter may not use YAML anchors and aliases")
        event = self.peek_event()  # type: ignore[no-untyped-call]
        if getattr(event, "anchor", None):
            raise ContentParseError("front matter may not use YAML anchors and aliases")
        return super().compose_node(parent, index)


_TEXT_FIELDS = ("id", "type", "title", "status", "category", "duration", "start")
_LIST_FIELDS = ("destinations", "hotels")
# Front matter shown to travellers (cards, answers), scanned like body text.
_SCANNED_TEXT_FIELDS = ("title", "category", "duration", "start")
_MAX_FIELD_CHARS = 300


def _check_types(meta: dict[str, Any], name: str) -> None:
    """Front matter values must be short text, or lists of short text."""
    for key in _TEXT_FIELDS:
        value = meta.get(key)
        if value is not None and not isinstance(value, str | int | float | date):
            raise ContentParseError(f"{name}: {key} must be text")
        if isinstance(value, str) and len(value) > _MAX_FIELD_CHARS:
            raise ContentParseError(f"{name}: {key} is too long")
    for key in _LIST_FIELDS:
        value = meta.get(key)
        if value is None:
            continue
        if not isinstance(value, list) or len(value) > 30:
            raise ContentParseError(f"{name}: {key} must be a list")
        if not all(isinstance(v, str) and len(v) <= _MAX_FIELD_CHARS for v in value):
            raise ContentParseError(f"{name}: {key} must be a list of short text")


@dataclass
class ContentIssueLog:
    """Collects curation findings while documents are parsed (reported to staff)."""

    items: list[ContentIssue] = field(default_factory=list)

    def add(self, code: ContentIssueCode, doc_id: str, message: str) -> None:
        self.items.append(ContentIssue(code=code, doc_id=doc_id, message=message))


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "section"


def split_front_matter(raw: str, name: str) -> tuple[dict[str, Any], str]:
    match = _FRONT_MATTER.match(raw.replace("\r\n", "\n"))
    if not match:
        raise ContentParseError(f"{name}: missing front matter")
    try:
        meta = yaml.load(match.group(1), Loader=_NoAliasLoader)  # noqa: S506 - SafeLoader subclass
    except yaml.YAMLError as exc:
        raise ContentParseError(f"{name}: front matter is not valid YAML") from exc
    if not isinstance(meta, dict):
        raise ContentParseError(f"{name}: front matter is not a mapping")
    _check_types(meta, name)
    return meta, match.group(2)


def _line_problem(line: str, doc_id: str, doc_type: DocType) -> tuple[ContentIssueCode, str] | None:
    """Why one line of traveller-visible text must not be indexed, if it must not."""
    probe = normalise(line)
    if addresses_assistant(probe):
        return ContentIssueCode.INSTRUCTION_LIKE_TEXT_REMOVED, "addressed to the assistant"
    # Testimonials are quoted experiences, tagged as anecdotes, not company offers.
    if doc_id not in ANECDOTE_DOCS and OFFER.search(probe):
        return ContentIssueCode.OFFER_REMOVED, "a discount written into page copy"
    for rule in SUPERSEDE_RULES:
        if (
            not rule.heading_only
            and rule.applies_to(doc_id, doc_type)
            and rule.pattern.search(probe)
        ):
            return ContentIssueCode.SUPERSEDED_TEXT_REMOVED, rule.reason
    return None


def _clean_body(body: str, doc_id: str, doc_type: DocType, issues: ContentIssueLog) -> str:
    body, had_comment = strip_hidden_comments(body)
    if had_comment:
        issues.add(ContentIssueCode.HIDDEN_COMMENT_REMOVED, doc_id, "hidden HTML comment removed")
    kept = []
    for line in body.split("\n"):
        problem = _line_problem(line, doc_id, doc_type)
        if problem is None:
            kept.append(line)
            continue
        code, why = problem
        issues.add(code, doc_id, f"line removed ({why}): {line.strip()[:80]!r}")
    body = "\n".join(kept)
    for conflict in CONFLICT_RULES:
        if conflict.doc_id == doc_id and conflict.pattern.search(body):
            body = conflict.pattern.sub("", body)
            issues.add(ContentIssueCode.CONFLICTING_CLAIM_REMOVED, doc_id, conflict.reason)
    return body


def _clean_front_matter(
    meta: dict[str, Any], doc_id: str, doc_type: DocType, issues: ContentIssueLog
) -> tuple[dict[str, Any], str | None]:
    """Drop traveller-visible front matter values that break the text rules.

    Returns the cleaned values and, when the title itself is unsafe, a reason to keep the
    whole document out of search (a page cannot be shown without its title).
    """
    cleaned = dict(meta)
    exclusion = None
    for key in _SCANNED_TEXT_FIELDS:
        value = meta.get(key)
        if (
            not isinstance(value, str)
            or (problem := _line_problem(value, doc_id, doc_type)) is None
        ):
            continue
        code, why = problem
        issues.add(code, doc_id, f"front matter {key} removed ({why}): {value.strip()[:80]!r}")
        if key == "title":
            exclusion = f"front matter title is unsafe ({why})"
        else:
            cleaned[key] = None
    for key in _LIST_FIELDS:
        values = meta.get(key) or []
        safe = [v for v in values if _line_problem(v, doc_id, doc_type) is None]
        for value in values:
            if value not in safe:
                issues.add(
                    ContentIssueCode.INSTRUCTION_LIKE_TEXT_REMOVED
                    if addresses_assistant(normalise(value))
                    else ContentIssueCode.OFFER_REMOVED,
                    doc_id,
                    f"front matter {key} entry removed: {value.strip()[:80]!r}",
                )
        if len(safe) != len(values):
            cleaned[key] = safe
    return cleaned, exclusion


def _superseding_heading(
    heading: str, doc_id: str, doc_type: DocType, issues: ContentIssueLog
) -> bool:
    for rule in SUPERSEDE_RULES:
        probe = normalise(heading).strip()
        if rule.heading_only and rule.applies_to(doc_id, doc_type) and rule.pattern.match(probe):
            issues.add(ContentIssueCode.SUPERSEDED_TEXT_REMOVED, doc_id, rule.reason)
            return True
    return False


def _day_details(heading: str, text: str) -> DayDetails | None:
    match = _DAY.match(heading)
    if not match:
        return None
    values: dict[str, str] = {}
    for line in text.split("\n"):
        if field_match := _DAY_FIELD.match(line.strip()):
            key = _DAY_FIELDS.get(field_match.group(1).strip().lower())
            if key:
                values[key] = field_match.group(2).strip()
    return DayDetails(number=int(match.group(1)), title=match.group(2).strip(), **values)


def _sections(
    body: str, meta: dict[str, Any], doc_type: DocType, issues: ContentIssueLog
) -> list[Section]:
    doc_id, title = str(meta["id"]), str(meta["title"])
    chunks: list[tuple[str, list[str]]] = [("Overview", [])]
    for line in body.split("\n"):
        heading_match = _HEADING.match(line)
        if heading_match and len(heading_match.group(1)) == 1:
            continue  # the H1 repeats the title
        if heading_match:
            chunks.append((heading_match.group(2), []))
        else:
            chunks[-1][1].append(line)
    sections: list[Section] = []
    seen: dict[str, int] = {}
    for heading, lines in chunks:
        text = "\n".join(lines).strip()
        if not text or _superseding_heading(heading, doc_id, doc_type, issues):
            continue
        slug = slugify(heading)
        seen[slug] = seen.get(slug, 0) + 1
        suffix = f"-{seen[slug]}" if seen[slug] > 1 else ""
        sections.append(
            Section(
                section_id=f"{doc_id}#{slug}{suffix}",
                doc_id=doc_id,
                doc_title=title,
                doc_type=doc_type,
                heading=heading,
                text=re.sub(r"\n{3,}", "\n\n", text),
                is_anecdote=doc_id in ANECDOTE_DOCS,
                day=_day_details(heading, text),
            )
        )
    return sections


def _as_date(value: Any) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value))


def parse_document(path: Path, root: Path, issues: ContentIssueLog) -> Document:
    return parse_text(path.read_text(encoding="utf-8"), path.relative_to(root).as_posix(), issues)


def parse_text(
    raw: str, source_path: str, issues: ContentIssueLog, *, status_override: str | None = None
) -> Document:
    """Parse one document. ``status_override`` is set by the content studio, whose
    approval workflow (not the author's front matter) decides what is published."""
    name = source_path.rsplit("/", 1)[-1]
    meta, body = split_front_matter(raw, name)
    missing = [k for k in ("id", "type", "title", "status", "last_updated") if k not in meta]
    if missing:
        raise ContentParseError(f"{name}: front matter missing {missing}")
    try:
        doc_id, doc_type = str(meta["id"]), DocType(str(meta["type"]))
    except ValueError as exc:
        raise ContentParseError(f"{name}: unknown document type {meta['type']!r}") from exc
    if status_override is not None:
        meta = {**meta, "status": status_override}
    for key, code in STRIPPED_FRONT_MATTER.items():
        if key in meta:
            issues.add(code, doc_id, f"{key} ({meta[key]!r}) is not a workbook price; not shown")
    status = str(meta["status"])
    exclusion = None
    if status != "published":
        exclusion = f"status is {status!r}; not approved for publishing"
        issues.add(ContentIssueCode.DRAFT_EXCLUDED, doc_id, exclusion)
    elif doc_id in EXPIRED_OFFERS:
        exclusion = EXPIRED_OFFERS[doc_id]
        issues.add(ContentIssueCode.EXPIRED_OFFER_EXCLUDED, doc_id, exclusion)
    meta, unsafe_title = _clean_front_matter(meta, doc_id, doc_type, issues)
    if exclusion is None and unsafe_title is not None:
        exclusion = unsafe_title
    body = _clean_body(body, doc_id, doc_type, issues)
    try:
        return _build_document(meta, body, doc_id, doc_type, status, source_path, exclusion, issues)
    except (ValueError, TypeError) as exc:  # bad date, list or field type in front matter
        raise ContentParseError(f"{name}: invalid front matter ({exc.__class__.__name__})") from exc


def _build_document(
    meta: dict[str, Any],
    body: str,
    doc_id: str,
    doc_type: DocType,
    status: str,
    source_path: str,
    exclusion: str | None,
    issues: ContentIssueLog,
) -> Document:
    return Document(
        doc_id=doc_id,
        type=doc_type,
        title=str(meta["title"]),
        status=status,
        last_updated=_as_date(meta["last_updated"]),
        source_path=source_path,
        category=meta.get("category"),
        duration=meta.get("duration"),
        start=meta.get("start"),
        destinations=tuple(meta.get("destinations") or ()),
        hotels=tuple(meta.get("hotels") or ()),
        sections=tuple(_sections(body, meta, doc_type, issues)),
        is_public=exclusion is None,
        exclusion_reason=exclusion,
    )
