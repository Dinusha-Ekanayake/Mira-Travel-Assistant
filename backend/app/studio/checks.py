"""Pre-publication checks for studio revisions. Deterministic code, never a model.

Blocking findings stop a revision from being submitted or published:
- embedded selling amounts or offers (prices come only from the rate workbook),
- text that addresses the assistant or hides in HTML comments,
- unsupported absolute claims and claims that contradict published facts,
- tour-page copy that restates terms an authoritative policy page now owns,
- malformed front matter, or an id that does not match the document being edited.

Warnings are shown to staff but do not stop publication, for example a tour without a
costing row. Approval never adds rates: such a tour is searchable once published, but
Mira still hands every price request for it to a specialist.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.content.curation import CONFLICT_RULES, HIDDEN_COMMENT, INSTRUCTION_LIKE, SUPERSEDE_RULES
from app.content.models import DocType, Document
from app.content.parser import ContentParseError, _Issues, _split_front_matter, parse_text
from app.rates.models import RateBook
from app.studio.models import CheckFinding, CheckReport, Severity

MAX_MARKDOWN_CHARS = 50_000

_MONEY = re.compile(
    r"(?:\b(?:USD|US\$|LKR|Rs\.?|EUR|GBP)\s?\d|[$€£]\s?\d"
    r"|\d[\d,.]*\s?(?:USD|LKR|EUR|GBP|dollars?|rupees?)\b)",
    re.IGNORECASE,
)
_OFFER = re.compile(r"\b\d{1,3}\s?%\s?(?:off|discount)\b|\bdiscount of \d", re.IGNORECASE)
_ABSOLUTE_CLAIMS = re.compile(
    r"\b(guaranteed?|100\s?%\s?(?:sure|certain|sighting)|always see|all year round"
    r"|year[- ]round sightings?|never (?:cancel+ed|rains?)|best (?:in|on) (?:the world|sri lanka)"
    r"|cheapest|lowest price|price match)\b",
    re.IGNORECASE,
)
_DOC_ID = re.compile(r"^[TDP]\d{2,3}$")
_ID_PREFIX = {
    DocType.TOUR: "T",
    DocType.DESTINATION: "D",
    DocType.POLICY: "P",
    DocType.FAQ: "P",
    DocType.PAGE: "P",
}
_HOTEL_STAY = re.compile(r"\s*\(.*\)\s*$")


@dataclass(frozen=True)
class CheckContext:
    """What a revision is checked against: the live catalogue and the rate workbook."""

    existing_ids: frozenset[str]
    destination_slugs: frozenset[str]
    rate_book: RateBook


def _block(code: str, message: str) -> CheckFinding:
    return CheckFinding(code=code, severity=Severity.BLOCK, message=message)


def _warn(code: str, message: str) -> CheckFinding:
    return CheckFinding(code=code, severity=Severity.WARN, message=message)


def _snippet(text: str, start: int, end: int) -> str:
    return text[max(0, start - 20) : end + 20].replace("\n", " ").strip()


def _text_findings(body: str, doc_id: str, doc_type: DocType) -> list[CheckFinding]:
    found: list[CheckFinding] = []
    if HIDDEN_COMMENT.search(body):
        found.append(_block("hidden_comment", "Remove the hidden HTML comment."))
    for line in body.split("\n"):
        if INSTRUCTION_LIKE.search(line):
            found.append(
                _block("instruction_like", f"Text addresses the assistant: {line.strip()[:80]!r}")
            )
    for pattern, code, why in (
        (_MONEY, "embedded_price", "Selling prices come only from the rate workbook"),
        (_OFFER, "embedded_offer", "Discounts and offers need a rate change, not page copy"),
        (_ABSOLUTE_CLAIMS, "unsupported_claim", "Absolute claim with no published support"),
    ):
        for match in pattern.finditer(body):
            found.append(_block(code, f"{why}: '{_snippet(body, match.start(), match.end())}'"))
    for conflict in CONFLICT_RULES:
        if conflict.doc_id == doc_id and conflict.pattern.search(body):
            found.append(_block("contradicts_published_fact", f"This {conflict.reason}."))
    if doc_type is DocType.TOUR:
        for rule in SUPERSEDE_RULES:
            if rule.heading_only:
                pattern = re.compile(rf"^#+\s*{rule.pattern.pattern.strip('^$')}\s*$", re.I | re.M)
                hit = pattern.search(body)
            else:
                hit = rule.pattern.search(body)
            if hit:
                found.append(
                    _block("superseded_policy", f"{rule.reason}; link to {rule.superseded_by}.")
                )
    return found


def _identity_findings(
    meta: dict[str, object], doc_type: DocType, editing: str | None, ctx: CheckContext
) -> list[CheckFinding]:
    doc_id = str(meta.get("id", ""))
    if editing is not None:
        if doc_id != editing:
            return [_block("id_mismatch", f"Front matter id {doc_id!r} must stay {editing!r}.")]
        return []
    found: list[CheckFinding] = []
    if not _DOC_ID.match(doc_id):
        found.append(_block("bad_id", "A new document id looks like T17, D11 or P07."))
    elif not doc_id.startswith(_ID_PREFIX[doc_type]):
        found.append(_block("bad_id", f"A {doc_type.value} id starts with {_ID_PREFIX[doc_type]}."))
    if doc_id in ctx.existing_ids:
        found.append(_block("id_taken", f"{doc_id} already exists; edit it instead."))
    return found


def _price_key_findings(meta: dict[str, object]) -> list[CheckFinding]:
    return [
        _block("embedded_price", f"Remove the front matter field {key!r}: prices come from rates.")
        for key in meta
        if "price" in str(key).lower() or "offer" in str(key).lower()
    ]


def _coverage_findings(
    doc: Document, meta: dict[str, object], ctx: CheckContext
) -> list[CheckFinding]:
    found: list[CheckFinding] = []
    if str(meta.get("status")) != "published":
        found.append(
            _warn("status_ignored", "Front matter status is ignored: approval decides publishing.")
        )
    if not doc.is_public:
        found.append(
            _warn("stays_hidden", f"Stays out of search after approval: {doc.exclusion_reason}")
        )
    if doc.type is not DocType.TOUR:
        return found
    if doc.doc_id not in ctx.rate_book.tours:
        found.append(
            _warn("no_costing_row", "No costing row: Mira will hand every price request to staff.")
        )
    hotel_names = {h.name.lower() for h in ctx.rate_book.hotels}
    for hotel in doc.hotels:
        name = _HOTEL_STAY.sub("", hotel).lower()
        if name not in hotel_names:
            found.append(_warn("hotel_without_rates", f"{hotel!r} has no hotel rate rows."))
    for slug in doc.destinations:
        if slug not in ctx.destination_slugs:
            found.append(
                _warn("unknown_destination", f"No published destination page for {slug!r}.")
            )
    if not doc.sections:
        found.append(_block("empty", "The page has no content."))
    return found


def check_revision(
    markdown: str, *, editing: str | None, ctx: CheckContext
) -> tuple[CheckReport, Document | None]:
    """Check one revision. Returns the report and, if it parses, the would-be live document."""
    if len(markdown) > MAX_MARKDOWN_CHARS:
        return CheckReport(findings=(_block("too_long", "The page is too long."),)), None
    try:
        meta, body = _split_front_matter(markdown, "revision")
        doc = parse_text(
            markdown, f"studio/{meta.get('id', 'new')}.md", _Issues(), status_override="published"
        )
    except ContentParseError as exc:
        return CheckReport(findings=(_block("malformed", str(exc)),)), None
    findings = [
        *_identity_findings(meta, doc.type, editing, ctx),
        *_price_key_findings(meta),
        *_text_findings(body, doc.doc_id, doc.type),
        *_coverage_findings(doc, meta, ctx),
    ]
    return CheckReport(findings=tuple(findings)), doc
