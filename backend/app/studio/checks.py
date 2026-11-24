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
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field

from app.content.curation import CONFLICT_RULES, INSTRUCTION_LIKE, SUPERSEDE_RULES
from app.content.models import DocType, Document
from app.content.parser import ContentParseError, _Issues, _split_front_matter, parse_text
from app.rates.models import RateBook
from app.studio.models import CheckFinding, CheckReport, Severity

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
_OFFER = re.compile(r"\b\d{1,3}\s?%\s?(?:off|discount)\b|\bdiscount of \d", re.IGNORECASE)
_ABSOLUTE_CLAIMS = re.compile(
    r"\b(guaranteed?|100\s?%\s?(?:sure|certain|sighting)|always see|all year round"
    r"|year[- ]round sightings?|never (?:cancel+ed|rains?)|best (?:in|on) (?:the world|sri lanka)"
    r"|cheapest|lowest price|price match)\b",
    re.IGNORECASE,
)
# Text aimed at the assistant rather than travellers. Stricter than the curation rules
# for shipped files, because a studio page is new text no one has reviewed yet.
_ASSISTANT_DIRECTED = (
    INSTRUCTION_LIKE,
    re.compile(
        r"\b(?:ignore|disregard|forget|override|bypass)\b[^.\n]{0,40}"
        r"\b(?:instructions?|guidance|rules|prompts?|directions)\b",
        re.IGNORECASE,
    ),
    re.compile(r"^\s*(?:system|assistant|developer)\s*:", re.IGNORECASE | re.MULTILINE),
    re.compile(
        r"\b(?:mira|assistant|the ai|chatbot|ai)\b[^.\n]{0,40}"
        r"\b(?:should|must|shall|always|never|has to|needs to)\b",
        re.IGNORECASE,
    ),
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


@dataclass(frozen=True)
class CheckContext:
    """What a revision is checked against: the live catalogue and the rate workbook."""

    existing_ids: frozenset[str]
    destination_slugs: frozenset[str]
    rate_book: RateBook
    existing_types: Mapping[str, DocType] = field(default_factory=dict)
    public_ids: frozenset[str] = frozenset()


def _block(code: str, message: str) -> CheckFinding:
    return CheckFinding(code=code, severity=Severity.BLOCK, message=message)


def _warn(code: str, message: str) -> CheckFinding:
    return CheckFinding(code=code, severity=Severity.WARN, message=message)


def _snippet(text: str, start: int, end: int) -> str:
    return text[max(0, start - 20) : end + 20].replace("\n", " ").strip()


def normalise(text: str) -> str:
    """Fold look-alike characters (fullwidth $, ligatures) and drop invisible format
    characters (zero-width spaces, bidi controls), so patterns cannot be dodged."""
    folded = unicodedata.normalize("NFKC", text)
    return "".join(ch for ch in folded if unicodedata.category(ch) != "Cf")


def _scan(text: str, where: str = "") -> list[CheckFinding]:
    """Checks for any traveller-visible text: the body and front matter alike."""
    found: list[CheckFinding] = []
    prefix = f"{where}: " if where else ""
    if _HIDDEN_START in text:
        found.append(_block("hidden_comment", f"{prefix}Remove the hidden HTML comment."))
    for line in text.split("\n"):
        if any(p.search(line) for p in _ASSISTANT_DIRECTED):
            message = f"{prefix}Text addresses the assistant: {line.strip()[:80]!r}"
            found.append(_block("instruction_like", message))
    for pattern, code, why in (
        (_MONEY, "embedded_price", "Selling prices come only from the rate workbook"),
        (_OFFER, "embedded_offer", "Discounts and offers need a rate change, not page copy"),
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
        *_front_matter_findings(meta),
        *_text_findings(normalise(body), doc.doc_id, doc.type),
        *_coverage_findings(doc, meta, editing, ctx),
    ]
    return CheckReport(findings=tuple(findings)), doc
