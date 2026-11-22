"""Remove personal details before anything is traced.

Two layers: callers pass only allowlisted structured fields into spans, and this
redaction runs on every value again (also as Langfuse's ``mask`` hook) so a mistake in
one place cannot export an email address, phone number or card number.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

REDACTED = "[redacted]"
MAX_STRING = 2_000
MAX_DEPTH = 8

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# Card-like: 13-19 digits, optionally grouped by spaces or dashes.
_CARD = re.compile(r"\b(?:\d[ -]?){12,18}\d\b")
# Phone-like: optional +, then 8+ digits with common separators.
_PHONE = re.compile(r"(?<![\w.])\+?\d[\d ().-]{6,}\d(?![\w])")
# Field names that hold contact or credential data, wherever they appear.
_SENSITIVE_KEY = re.compile(
    r"(^|_)(name|first_?name|last_?name|full_?name|email|phone|mobile|address|card|"
    r"cvv|cvc|passport|password|secret|token|cookie|session_?token|authorization|"
    r"notes?|contact)($|_)",
    re.IGNORECASE,
)
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")


def redact_text(text: str) -> str:
    if _ISO_DATE.match(text) and len(text) <= 32:
        return text  # dates and timestamps are not personal details here
    text = _EMAIL.sub("[email]", text)
    text = _CARD.sub("[card]", text)
    text = _PHONE.sub("[phone]", text)
    if len(text) > MAX_STRING:
        text = text[:MAX_STRING] + "…[truncated]"
    return text


def redact(data: Any, _depth: int = 0) -> Any:
    """Return a JSON-safe copy with personal details removed."""
    if _depth > MAX_DEPTH:
        return "[depth-limit]"
    if data is None or isinstance(data, bool | int | float):
        return data
    if isinstance(data, str):
        return redact_text(data)
    if isinstance(data, Mapping):
        return {
            str(k): (REDACTED if _SENSITIVE_KEY.search(str(k)) else redact(v, _depth + 1))
            for k, v in data.items()
        }
    if isinstance(data, Sequence | set | frozenset):
        return [redact(v, _depth + 1) for v in data][:200]
    return redact_text(str(data))


def describe_user_text(text: str) -> dict[str, Any]:
    """What may be traced about a traveller's raw message: its shape, never its words.

    Regexes catch emails, phones and cards but not names in free text, so raw chat is
    never exported (plan section 5). Spans record this summary plus the structured
    fields the router extracts (intent, party size, dates, tour ids).
    """
    return {
        "chars": len(text),
        "contains_contact_details": bool(
            _EMAIL.search(text) or _CARD.search(text) or _PHONE.search(text)
        ),
    }


def langfuse_mask(*, data: Any, **_: Any) -> Any:
    """Langfuse ``mask`` hook: the last redaction pass before export."""
    return redact(data)
