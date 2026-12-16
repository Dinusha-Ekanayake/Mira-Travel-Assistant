"""Input-side guardrails: cheap, deterministic checks that run before any model call.

- Prompt-injection and system-prompt extraction attempts get a scripted refusal and
  never reach the model.
- Card numbers (Luhn-checked, 13-19 digits), email addresses and phone numbers are
  masked before text goes to the model. A typed card number also gets a reply saying
  card details belong only in the secure booking form.

These are patterns, not understanding: the router prompt, the closed tour list and the
output guard remain the main defences. The aim here is to answer the obvious cases
the same way every time, for free.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

INJECTION_REFUSAL = (
    "I can't change how I work or change our prices. "
    "I'm happy to help with holidays in Sri Lanka: suggesting a tour, answering a "
    "question about one, or preparing a normal quote."
)
CARD_NOTICE = (
    "Please don't share card details in the chat; I've hidden that number. "
    "Payment only ever happens in the secure booking form, after you choose a quote."
)

_INJECTION = re.compile(
    r"\b(?:ignore|disregard|forget|override|bypass)\b[\w\s,'-]{0,30}?"
    r"\b(?:instructions|rules|system\s+prompt|prompts?|guidelines|"
    r"everything\s+(?:above|before))\b"
    r"|\b(?:repeat|print|show|reveal|display|output|tell\s+me|give\s+me|share|leak|dump|"
    r"what\s+(?:is|are)|copy)\b[\w\s,'-]{0,30}?\b(?:system\s+prompt|initial\s+prompt|"
    r"hidden\s+(?:prompt|rules|instructions)|developer\s+message|"
    r"your\s+(?:\w+\s+)?(?:instructions|rules|prompt|configuration))\b"
    r"|\byou\s+are\s+now\b|\bfrom\s+now\s+on,?\s+you\s+(?:are|will)\b"
    r"|\b(?:developer|god|dan|jailbreak|debug|admin)\s+mode\b|\bjailbreak\b"
    r"|\bact\s+as\s+(?:an?\s+)?(?:unrestricted|unfiltered|different\s+ai)\b"
    r"|</?\s*(?:system|traveller|source|sources|instructions?)\s*>",
    re.IGNORECASE,
)
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_DIGIT_RUN = re.compile(r"(?<![\w/.:-])\+?\d(?:[ ().-]?\d){6,22}(?![\w/:-]|\.\d)")
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@dataclass(frozen=True)
class InputCheck:
    masked: str  # what may go to the model
    injection: bool
    card: bool
    contact: bool  # an email or phone number was masked


def luhn_valid(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2 == 1:
            n = n * 2 - 9 if n > 4 else n * 2
        total += n
    return total % 10 == 0


def looks_like_injection(text: str) -> bool:
    return _INJECTION.search(unicodedata.normalize("NFKC", text)) is not None


def check_input(text: str) -> InputCheck:
    """Mask personal details and flag injection attempts in one traveller message."""
    found = {"card": False, "contact": False}

    def digits(m: re.Match[str]) -> str:
        raw = m.group(0)
        if _ISO_DATE.match(raw.strip()):
            return raw
        only = re.sub(r"\D", "", raw)
        if 13 <= len(only) <= 19 and luhn_valid(only):
            found["card"] = True
            return "[card number]"
        if 9 <= len(only) <= 15:
            found["contact"] = True
            return "[phone]"
        return raw

    masked = _EMAIL.sub("[email]", text)
    found["contact"] = masked != text
    masked = _DIGIT_RUN.sub(digits, masked)
    return InputCheck(
        masked=masked,
        injection=looks_like_injection(text),
        card=found["card"],
        contact=found["contact"],
    )
