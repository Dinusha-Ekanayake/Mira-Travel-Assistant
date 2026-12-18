"""Pre-publication checks for studio revisions. Deterministic code, never a model.

Blocking findings stop a revision from being submitted or published:
- embedded selling amounts or offers (prices come only from the rate workbook),
- text that addresses the assistant or hides in HTML comments,
- unsupported absolute claims and claims that contradict published facts,
- tour-page copy that restates terms an authoritative policy page now owns,
- malformed front matter, or an id that does not match the document being edited.

Warnings are shown to staff but do not stop publication, for example a tour without a
costing row, or an image the brand assets do not include (the dataset supplies no
photos, so such an image cannot be shown; staff are told it is unavailable). Approval
never adds rates: such a tour is searchable once published, but Mira still hands every
price request for it to a specialist.

Limit on evidence: these checks cannot verify a new factual statement (a distance, a
duration, a count). New measurable details are flagged as a warning so the approver
checks them against a source before approving; approval is that human check.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from app.content.consistency import duration_conflict
from app.content.curation import CONFLICT_RULES, SUPERSEDE_RULES
from app.content.models import DocType, Document
from app.content.parser import ContentIssueLog, ContentParseError, parse_text, split_front_matter
from app.content.rules import ASSISTANT_DIRECTED, OFFER, normalise
from app.rates.models import RateBook
from app.studio.models import CheckFinding, CheckReport, Severity

__all__ = [
    "IMAGE_SUFFIXES",
    "MAX_MARKDOWN_CHARS",
    "CheckContext",
    "available_images",
    "check_revision",
    "normalise",
]

MAX_MARKDOWN_CHARS = 50_000

_CURRENCY_CODES = r"USD|US\$|LKR|Rs\.?|INR|EUR|GBP|AUD|CAD|NZD|SGD|JPY|CNY|CHF|AED"
_NUMBER_WORDS = (
    r"one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty"
    r"|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|million"
)
_MONEY = re.compile(
    rf"(?:\b(?:{_CURRENCY_CODES})\s?\d|[$€£¥₹₨]\s?\d"
    # Repetition is bounded so a long run of digits or number words stays linear-time.
    rf"|\d[\d,.]{{0,15}}\s?(?:{_CURRENCY_CODES}|dollars?|rupees?|euros?|pounds?)\b"
    rf"|\b(?:(?:{_NUMBER_WORDS})[\s-]+){{1,6}}(?:dollars?|rupees?|euros?|pounds?|bucks)\b)",
    re.IGNORECASE,
)
_ABSOLUTE_CLAIMS = re.compile(
    r"\b(guaranteed?|100\s?%\s?(?:sure|certain|sighting)|always see|all year round"
    r"|year[- ]round sightings?|never (?:cancel+ed|rains?)|best (?:in|on) (?:the world|sri lanka)"
    r"|cheapest|lowest price|price match)\b",
    re.IGNORECASE,
)
_HIDDEN_START = "<!--"
_DOC_ID = re.compile(r"^[TDP]\d{2,3}$")
_ID_PREFIX = {
    DocType.TOUR: "T",
    DocType.DESTINATION: "D",
    DocType.POLICY: "P",
    DocType.FAQ: "P",
    DocType.PAGE: "P",
}
_HOTEL_STAY = re.compile(r"\s*\(.*\)\s*$")
IMAGE_SUFFIXES = frozenset({".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".avif"})
_IMAGE_REFS = (
    re.compile(r"!\[[^\]\n]{0,200}\]\(\s*<?([^)\s>]{1,300})"),  # markdown image
    re.compile(r"<img\b[^>]{0,300}?\bsrc\s*=\s*[\"']([^\"']{1,300})", re.IGNORECASE),
    re.compile(
        r"(?<![\w/.-])((?:[\w~:-]+/){0,8}[\w~-][\w.~-]{0,100}\.(?:jpe?g|png|gif|webp|svg|avif))\b",
        re.IGNORECASE,
    ),
)
# Measurable details (distances, durations, heights, counts) that need a source.
_MEASURED_FACT = re.compile(
    r"\b\d[\d,.]{0,8}\s?(?:km|kilometres?|kilometers?|miles?|metres?|meters?|m|feet|ft"
    r"|hours?|hrs?|minutes?|mins?|steps|species|acres|hectares|°c|%)(?![\w])",
    re.IGNORECASE,
)
_MAX_LISTED = 3
_HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*$", re.MULTILINE)


@dataclass(frozen=True)
class CheckContext:
    """What a revision is checked against: the live catalogue and the rate workbook."""

    existing_ids: frozenset[str]
    destination_slugs: frozenset[str]
    rate_book: RateBook
    existing_types: Mapping[str, DocType] = field(default_factory=dict)
    public_ids: frozenset[str] = frozenset()
    # Image files staff may use (dataset brand/ assets and published assets), as
    # relative paths; a reference matches by path or file name.
    image_assets: frozenset[str] = frozenset()
    # The live text of each document, to tell new factual details from existing ones.
    live_text: Mapping[str, str] = field(default_factory=dict)


def available_images(roots: Iterable[Path]) -> frozenset[str]:
    """Image files under the given asset folders, as paths relative to each folder."""
    found: set[str] = set()
    for root in roots:
        if not root.is_dir():
            continue
        for path in root.rglob("*"):
            if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES:
                found.add(path.relative_to(root).as_posix())
    return frozenset(found)


def _block(code: str, message: str) -> CheckFinding:
    return CheckFinding(code=code, severity=Severity.BLOCK, message=message)


def _warn(code: str, message: str) -> CheckFinding:
    return CheckFinding(code=code, severity=Severity.WARN, message=message)


def _snippet(text: str, start: int, end: int) -> str:
    return text[max(0, start - 20) : end + 20].replace("\n", " ").strip()


def _scan(text: str, where: str = "") -> list[CheckFinding]:
    """Checks for any traveller-visible text: the body and front matter alike."""
    found: list[CheckFinding] = []
    prefix = f"{where}: " if where else ""
    if _HIDDEN_START in text:
        found.append(_block("hidden_comment", f"{prefix}Remove the hidden HTML comment."))
    for line in text.split("\n"):
        if any(p.search(line) for p in ASSISTANT_DIRECTED):
            message = f"{prefix}Text addresses the assistant: {line.strip()[:80]!r}"
            found.append(_block("instruction_like", message))
    for pattern, code, why in (
        (_MONEY, "embedded_price", "Selling prices come only from the rate workbook"),
        (OFFER, "embedded_offer", "Discounts and offers need a rate change, not page copy"),
        (_ABSOLUTE_CLAIMS, "unsupported_claim", "Absolute claim with no published support"),
    ):
        for match in pattern.finditer(text):
            snippet = _snippet(text, match.start(), match.end())
            found.append(_block(code, f"{prefix}{why}: '{snippet}'"))
    return found


def _front_matter_findings(meta: dict[str, object]) -> list[CheckFinding]:
    found: list[CheckFinding] = []
    for key, value in meta.items():
        if key in {"id", "type", "status", "last_updated"}:
            continue
        values = value if isinstance(value, list) else [value]
        for item in values:
            if isinstance(item, str):
                found += _scan(normalise(item), where=str(key))
    return found


def _text_findings(body: str, doc_id: str, doc_type: DocType) -> list[CheckFinding]:
    found = _scan(body)
    for conflict in CONFLICT_RULES:
        if conflict.doc_id == doc_id and conflict.pattern.search(body):
            found.append(_block("contradicts_published_fact", f"This {conflict.reason}."))
    headings = [m.group(1).strip() for m in _HEADING.finditer(body)]
    for rule in SUPERSEDE_RULES:
        if not rule.applies_to(doc_id, doc_type):
            continue
        if rule.heading_only:
            hit = any(rule.pattern.match(h) for h in headings)
        else:
            hit = rule.pattern.search(body) is not None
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
        current = ctx.existing_types.get(editing)
        if current is not None and current is not doc_type:
            message = f"{editing} is a {current.value} page, and its type cannot change."
            return [_block("type_changed", message)]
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
    doc: Document, meta: dict[str, object], editing: str | None, ctx: CheckContext
) -> list[CheckFinding]:
    found: list[CheckFinding] = []
    if editing is not None and editing not in ctx.public_ids:
        found.append(
            _warn(
                "status_ignored",
                "Approval will publish a page that is not live now "
                f"(front matter status {meta.get('status')!r}). Check this is intended.",
            )
        )
    elif str(meta.get("status")) != "published":
        found.append(
            _warn("status_ignored", "Front matter status is ignored: approval decides publishing.")
        )
    if not doc.is_public:
        # An exclusion approval cannot lift (for example an expired offer): never publish.
        reason = f"Would stay out of search even if approved: {doc.exclusion_reason}"
        found.append(_block("stays_hidden", reason))
    if doc.type is not DocType.TOUR:
        return found
    row = ctx.rate_book.tours.get(doc.doc_id)
    if row is None:
        found.append(
            _warn("no_costing_row", "No costing row: Mira will hand every price request to staff.")
        )
    elif row.not_launched:
        found.append(
            _warn(
                "costing_not_launched",
                f"The costing row note says {row.notes!r} ({row.provenance.get('notes')}): "
                "Mira will hand every price request to staff until the row is launched.",
            )
        )
    if (conflict := duration_conflict(doc, ctx.rate_book)) is not None:
        found.append(_warn("duration_conflict", f"Duration differs: {conflict.staff_message}."))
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


def _image_refs(markdown: str) -> list[str]:
    refs: dict[str, None] = {}
    for pattern in _IMAGE_REFS:
        for match in pattern.finditer(markdown):
            refs.setdefault(match.group(1).strip(), None)
    return list(refs)


def _image_available(ref: str, assets: frozenset[str]) -> bool:
    if re.match(r"^[a-z][a-z0-9+.-]*:", ref, re.IGNORECASE):
        return False  # an outside address: no rights and no copy in our assets
    path = ref.split("#", 1)[0].split("?", 1)[0].lstrip("./")
    names = {PurePosixPath(a).name for a in assets}
    return path in assets or PurePosixPath(path).name in names


def _image_findings(markdown: str, ctx: CheckContext) -> list[CheckFinding]:
    """Tell staff when a requested image is not among the approved assets."""
    return [
        _warn(
            "image_unavailable",
            f"The image {ref[:80]!r} is not in our brand or published assets, so it can't "
            "be shown. Ask for the asset, or use the brand colours and approved text instead.",
        )
        for ref in _image_refs(markdown)
        if not _image_available(ref, ctx.image_assets)
    ]


def _flat(text: str) -> str:
    return " ".join(text.lower().split())


def _evidence_findings(body: str, doc_id: str, ctx: CheckContext) -> list[CheckFinding]:
    """New measurable details the studio cannot verify: the approver checks a source."""
    live = _flat(ctx.live_text.get(doc_id, ""))
    new = list(
        dict.fromkeys(
            m.group(0).strip()
            for m in _MEASURED_FACT.finditer(body)
            if _flat(m.group(0)) not in live
        )
    )
    if not new:
        return []
    listed = ", ".join(repr(n) for n in new[:_MAX_LISTED])
    more = f" and {len(new) - _MAX_LISTED} more" if len(new) > _MAX_LISTED else ""
    return [
        _warn(
            "facts_need_evidence",
            f"New factual details ({listed}{more}) can't be verified by these checks. "
            "Confirm each against a source before approving.",
        )
    ]


def check_revision(
    markdown: str, *, editing: str | None, ctx: CheckContext
) -> tuple[CheckReport, Document | None]:
    """Check one revision. Returns the report and, if it parses, the would-be live document."""
    if len(markdown) > MAX_MARKDOWN_CHARS:
        return CheckReport(findings=(_block("too_long", "The page is too long."),)), None
    try:
        meta, body = split_front_matter(markdown, "revision")
        doc = parse_text(
            markdown,
            f"studio/{meta.get('id', 'new')}.md",
            ContentIssueLog(),
            status_override="published",
        )
    except ContentParseError as exc:
        return CheckReport(findings=(_block("malformed", str(exc)),)), None
    findings = [
        *_identity_findings(meta, doc.type, editing, ctx),
        *_price_key_findings(meta),
        *_front_matter_findings(meta),
        *_text_findings(normalise(body), doc.doc_id, doc.type),
        *_coverage_findings(doc, meta, editing, ctx),
        *_image_findings(markdown, ctx),
        *_evidence_findings(normalise(body), doc.doc_id, ctx),
    ]
    return CheckReport(findings=tuple(findings)), doc
