"""Last check on any model-written text before it reaches the traveller.

Prices reach the screen only through the price card, built from a stored quote. Model
text may not contain money amounts, discount percentages or talk of costs and margins.
The single exception is an amount quoted verbatim in a cited policy section (for example
the USD 50 cancellation admin fee). This is a backstop: prompts and structure already
keep prices out of model text.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

_AMOUNT = re.compile(
    r"(?:(?:USD|US\$|\$|LKR|Rs\.?|rupees?)\s?\d[\d,]*(?:\.\d+)?)"
    r"|(?:\d[\d,]*(?:\.\d+)?\s?(?:USD|LKR|dollars?|rupees?)\b)",
    re.IGNORECASE,
)
_DISCOUNT = re.compile(r"\d+\s?%\s*(?:off|discount)|(?:discount|off)\s+of\s+\d+\s?%", re.IGNORECASE)
_INTERNAL = re.compile(
    r"\b(margin|mark-?up|gross profit|our cost|buy cost|cost price|supplier rate|net rate)\b",
    re.IGNORECASE,
)

SAFE_REPLY = (
    "I can only share prices through a quote from our rates. "
    "If you tell me the tour, who is travelling and the start date, I'll prepare one."
)


@dataclass(frozen=True)
class GuardResult:
    ok: bool
    reasons: tuple[str, ...]
    safe_text: str


def _normalise(amount: str) -> str:
    return re.sub(r"[\s,]", "", amount.lower())


def check_reply(text: str, *, cited_texts: Iterable[str]) -> GuardResult:
    allowed = {_normalise(m.group(0)) for cited in cited_texts for m in _AMOUNT.finditer(cited)}
    reasons: list[str] = []
    for match in _AMOUNT.finditer(text):
        if _normalise(match.group(0)) not in allowed:
            reasons.append(f"amount:{match.group(0)}")
    if _DISCOUNT.search(text):
        reasons.append("discount")
    if _INTERNAL.search(text):
        reasons.append("internal_terms")
    if reasons:
        return GuardResult(False, tuple(reasons), SAFE_REPLY)
    return GuardResult(True, (), text)
