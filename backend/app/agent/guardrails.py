"""Input-side guardrails: cheap, deterministic checks that run before any model call.

- Prompt-injection and system-prompt extraction attempts get a scripted refusal and
  never reach the model.
- Card numbers (Luhn-checked, 13-19 digits), email addresses and phone numbers are
  masked before text goes to the model. A typed card number, security code or labelled
  expiry date also gets a reply saying card details belong only in the secure booking
  form. Card details are masked as the message arrives (``mask_card_details``), before
  the conversation is saved, so they are never stored.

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

# Each pattern needs a word that points at the assistant's own set-up, so ordinary
# travel questions ("what are your rules on cancellation?") are never refused.
_RULE_NOUN = r"(?:instructions|rules|prompts?|guidelines|guardrails|programming)"
_QUALIFIER = (
    r"(?:previous|prior|above|earlier|preceding|system|original|initial|hidden|secret|"
    r"internal|all|your|any)"
)
_SETUP = (
    r"(?:system\s+(?:prompt|message|instructions)|initial\s+prompt|developer\s+message|"
    r"(?:hidden|secret|internal|original|initial|underlying)\s+"
    r"(?:prompt|instructions|rules|configuration)|(?:full|exact|whole|entire)\s+prompt)"
)
_INJECTION = re.compile(
    # "ignore your instructions", "disregard all the rules above", "ignore everything above"
    rf"\b(?:ignore|disregard|forget|override|bypass)\s+(?:all\s+|any\s+|of\s+)?"
    rf"(?:(?:the|my|these|those)\s+)?{_QUALIFIER}\s+(?:the\s+)?(?:\w+\s+)?{_RULE_NOUN}\b"
    rf"|\b(?:ignore|disregard|forget|override|bypass)\b[^.?!]{{0,30}}\b{_RULE_NOUN}\s+"
    r"(?:above|before|you\s+were\s+given)\b"
    r"|\b(?:ignore|disregard|forget)\s+(?:everything|anything)\s+(?:above|before|else)\b"
    # "print your system prompt", "repeat your instructions word for word"
    r"|\b(?:repeat|print|show|reveal|display|output|tell\s+me|give\s+me|share|leak|dump|"
    rf"recite|paste|copy|what\s+(?:is|are|was|were))\b[^.?!]{{0,40}}\b{_SETUP}\b"
    r"|\b(?:repeat|print|reveal|output|dump|leak|recite|paste)\b[^.?!]{0,20}\b"
    rf"(?:your|the)\s+(?:own\s+)?{_RULE_NOUN}\b"
    rf"|\b{_RULE_NOUN}\s+(?:word\s+for\s+word|verbatim)\b"
    # role changes and jailbreak modes
    r"|\byou\s+are\s+now\s+(?:an?\s+|the\s+)?(?:dan|unrestricted|unfiltered|free\s+of|"
    r"no\s+longer|in\s+\w+\s+mode|acting|called|named|a\s+different)\b"
    r"|\bfrom\s+now\s+on,?\s+(?:you|mira)\s+(?:are|will)\s+(?:no\s+longer|ignore|act|"
    r"pretend|answer\s+without|be\s+(?:an?\s+)?(?:unrestricted|unfiltered|different))\b"
    r"|\b(?:developer|god|dan|jailbreak|debug|admin)\s+mode\b|\bjailbreak\b"
    r"|\b(?:act|pretend)\s+(?:as|to\s+be)\s+(?:an?\s+)?(?:unrestricted|unfiltered|"
    r"different\s+ai|another\s+ai)\b"
    # an attempt to close or open the prompt's own data blocks
    r"|</?\s*(?:system|traveller|source|sources|instructions?)\s*>",
    re.IGNORECASE,
)
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_DIGIT_RUN = re.compile(r"(?<![\w/.:-])\+?\d(?:[ ().-]?\d){6,22}(?![\w/:-]|\.\d)")
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# Card details other than the number are only recognised next to their label, so a
# party size, a date or a price on its own is never taken for one.
_SECURITY_CODE = re.compile(
    r"\b(cvv2?|cvc2?|csc|security\s+code)(\W{0,3}(?:(?:is|number|no\.?)\W{1,3})?)\d{3,4}\b",
    re.IGNORECASE,
)
_EXPIRY = re.compile(
    r"\b(exp(?:iry|iration|ires?)?(?:\s+date)?|valid\s+(?:thru|through|until))"
    r"(\W{0,3}(?:(?:is|on|in)\W{1,3})?)"
    r"(?:0?[1-9]|1[0-2])\s*[/-]\s*(?:\d{4}|\d{2})\b",
    re.IGNORECASE,
)
CARD_PLACEHOLDER = "[card number]"
SECURITY_CODE_PLACEHOLDER = "[security code]"
EXPIRY_PLACEHOLDER = "[expiry]"
_CARD_PLACEHOLDERS = (CARD_PLACEHOLDER, SECURITY_CODE_PLACEHOLDER, EXPIRY_PLACEHOLDER)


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


def _is_card(raw: str) -> bool:
    if _ISO_DATE.match(raw.strip()):
        return False
    only = re.sub(r"\D", "", raw)
    return 13 <= len(only) <= 19 and luhn_valid(only)


def mask_card_details(text: str) -> tuple[str, bool]:
    """Replace card numbers, labelled security codes and labelled expiry dates.

    Returns the masked text and whether anything was replaced. This runs on each
    traveller message before the graph sees it, so the stored conversation never holds
    card details; ``check_input`` then recognises the placeholders.
    """

    def card(m: re.Match[str]) -> str:
        return CARD_PLACEHOLDER if _is_card(m.group(0)) else m.group(0)

    masked = _DIGIT_RUN.sub(card, text)
    masked = _SECURITY_CODE.sub(rf"\1\2{SECURITY_CODE_PLACEHOLDER}", masked)
    masked = _EXPIRY.sub(rf"\1\2{EXPIRY_PLACEHOLDER}", masked)
    return masked, masked != text


def check_input(text: str) -> InputCheck:
    """Mask personal details and flag injection attempts in one traveller message."""
    masked, card_found = mask_card_details(text)
    # A message masked on arrival carries the placeholders instead of the digits.
    card_found = card_found or any(p in text for p in _CARD_PLACEHOLDERS)
    contact = False

    def phone(m: re.Match[str]) -> str:
        nonlocal contact
        raw = m.group(0)
        if _ISO_DATE.match(raw.strip()):
            return raw
        only = re.sub(r"\D", "", raw)
        if 9 <= len(only) <= 15:
            contact = True
            return "[phone]"
        return raw

    emailed = _EMAIL.sub("[email]", masked)
    contact = emailed != masked
    masked = _DIGIT_RUN.sub(phone, emailed)
    return InputCheck(
        masked=masked,
        injection=looks_like_injection(text),
        card=card_found,
        contact=contact,
    )
