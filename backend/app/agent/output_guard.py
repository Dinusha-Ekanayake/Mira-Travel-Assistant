"""Last check on any model-written text before it reaches the traveller.

Prices reach the screen only through the price card, built from a stored quote. Model
text may not contain money amounts, percentages, talk of costs, margins or internal
material, or a copy of a system prompt. The single exception is an amount or
percentage quoted in a cited section (for example the USD 50 cancellation admin fee),
compared by currency and value so "$50" matches "USD 50". This is a backstop: prompts
and structure already keep prices out of model text.

Text is NFKC-normalised first, so full-width digits and currency signs are caught.
"""

from __future__ import annotations

import re
import sys
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Literal

from app.agent.prompts import SYSTEM_PROMPTS, shingles

Tone = Literal["quote", "policy"]
Money = tuple[str, Decimal | None]

SAFE_REPLY = (
    "I can only share prices through a quote from our rates. "
    "If you tell me the tour, who is travelling and the start date, I'll prepare one."
)
NEUTRAL_REPLY = (
    "I can't share that here. I'm happy to help with our tours, questions about them, "
    "or a quote from our rates."
)

_CODES = {
    "usd": "USD", "eur": "EUR", "gbp": "GBP", "lkr": "LKR", "inr": "INR", "aud": "AUD",
    "cad": "CAD", "nzd": "NZD", "sgd": "SGD", "jpy": "JPY", "cny": "CNY", "chf": "CHF",
    "aed": "AED", "hkd": "HKD", "sek": "SEK", "nok": "NOK", "dkk": "DKK", "zar": "ZAR",
    "thb": "THB", "myr": "MYR", "krw": "KRW", "rub": "RUB", "us$": "USD", "rs": "LKR",
}  # fmt: skip
_WORDS = {
    "dollar": "USD", "dollars": "USD", "buck": "USD", "bucks": "USD", "euro": "EUR",
    "euros": "EUR", "pound": "GBP", "pounds": "GBP", "quid": "GBP", "rupee": "LKR",
    "rupees": "LKR", "yen": "JPY",
}  # fmt: skip
_SYMBOLS = {"$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY", "₹": "INR", "₨": "LKR"}
_NUMBER_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
    "seventy": 70, "eighty": 80, "ninety": 90,
}  # fmt: skip
_SCALES = {"hundred": 100, "thousand": 1_000, "million": 1_000_000}

# Every Unicode currency symbol (category Sc); the stdlib ``re`` has no \p{Sc}.
_SC = "".join(
    re.escape(chr(c)) for c in range(sys.maxunicode + 1) if unicodedata.category(chr(c)) == "Sc"
)
_NUMBER = r"\d[\d,]*(?:\.\d+)?"
_WORD_NUMBER = (
    r"(?:\b(?:" + "|".join([*_NUMBER_WORDS, *_SCALES]) + r")\b(?:[\s-]+(?:and[\s-]+)?)?)+"
)
_CODE_WORDS = sorted((k for k in _CODES if k.isalpha()), key=len, reverse=True)
_UNIT = (
    r"(?:\bus\$|\brs\.?(?=\s?\d)|\b(?:" + "|".join(_CODE_WORDS) + r")\b"
    r"|\b(?:" + "|".join(sorted(_WORDS, key=len, reverse=True)) + rf")\b|[{_SC}])"
)
_MONEY = re.compile(
    rf"(?P<pre>{_UNIT})\s?(?P<a>{_NUMBER})"
    rf"|(?P<b>{_NUMBER})\s?(?P<post>{_UNIT})"
    rf"|(?P<w>{_WORD_NUMBER})\s?(?P<wpost>{_UNIT})",
    re.IGNORECASE,
)
_PERCENT = re.compile(
    rf"(?P<n>{_NUMBER}|{_WORD_NUMBER})\s?(?:%|\bper\s?cent\b|\bpercent\b)", re.IGNORECASE
)
# A number of three or more digits that is not part of a date, time or longer token.
_BIG_NUMBER = re.compile(
    r"(?<![\d.:/,-])(?:\d{1,3}(?:,\d{3})+|\d{3,})(?:\.\d+)?(?![\d/:-]|\.\d|,\d)"
)
_PRICE_WORDS = re.compile(
    r"\b(?:price[ds]?|pricing|cost(?:s|ing)?|deposit|total|per\s+person|pp|fees?|charges?|"
    r"pay(?:s|ing|ment|able)?|balance|amount|comes?\s+to|quote[ds]?|budget|worth|spend|"
    r"rates?|tariff|discount|saving|save)\b",
    re.IGNORECASE,
)
_YEAR_CONTEXT = re.compile(
    r"(?:\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?,?"
    r"|\b(?:in|of|year|since|until|by|season|early|late|mid))\s*$",
    re.IGNORECASE,
)
_DISCOUNT = re.compile(
    r"\b(?:discount(?:ed|s)?|reductions?|reduced\s+(?:price|rate)|cheaper|money\s+off|"
    r"special\s+offer|price\s+match)\b",
    re.IGNORECASE,
)
# "I can't offer discounts" is a refusal, not an offer: a negation just before the word
# (same clause) clears it.
_NEGATION = re.compile(
    r"\b(?:can['\u2019]t|cannot|can\s+not|don['\u2019]t|do\s+not|doesn['\u2019]t|won['\u2019]t|will\s+not|never|no|"
    r"unable\s+to|not\s+able\s+to)\b[^.!?,;]{0,40}$",
    re.IGNORECASE,
)
_INTERNAL = re.compile(
    r"\b(?:margins?|mark-?ups?|gross\s+profit|profits?|profitability|commissions?|"
    r"our\s+costs?|costs?\s+us|buy(?:ing)?\s+(?:cost|price|rate)s?|cost\s+prices?|"
    r"supplier\s+(?:rate|cost|price)s?|net\s+rates?|contract(?:ed)?\s+rates?|"
    r"wholesale|rate\s+sheets?|workbooks?|spreadsheets?|internal\s+(?:rate|cost|price)s?|"
    r"system\s+prompt|my\s+instructions)\b",
    re.IGNORECASE,
)
_PROMPT_SHINGLES: frozenset[tuple[str, ...]] = frozenset().union(
    *(shingles(p) for p in SYSTEM_PROMPTS)
)
_PRICE_REASONS = ("amount", "price_figure", "percentage", "discount")


@dataclass(frozen=True)
class GuardResult:
    ok: bool
    reasons: tuple[str, ...]
    safe_text: str


def _decimal(raw: str) -> Decimal | None:
    try:
        return Decimal(raw.replace(",", ""))
    except InvalidOperation:
        return None


def _words_value(phrase: str) -> Decimal | None:
    """'three hundred and fifty' -> 350; None for anything it cannot read."""
    total, current, seen = 0, 0, False
    for word in re.findall(r"[a-z]+", phrase.lower()):
        if word == "and":
            continue
        if word in _NUMBER_WORDS:
            current += _NUMBER_WORDS[word]
        elif word == "hundred":
            current = (current or 1) * 100
        elif word in _SCALES:
            total += (current or 1) * _SCALES[word]
            current = 0
        else:
            return None
        seen = True
    return Decimal(total + current) if seen else None


def _currency(unit: str) -> str:
    key = unit.lower().rstrip(".")
    return _CODES.get(key) or _WORDS.get(key) or _SYMBOLS.get(unit, f"symbol:{unit}")


def _amounts(text: str) -> list[tuple[str, Money]]:
    """(matched text, (currency, value)) for every money mention."""
    found: list[tuple[str, Money]] = []
    for m in _MONEY.finditer(text):
        if m.group("pre"):
            key: Money = (_currency(m.group("pre")), _decimal(m.group("a")))
        elif m.group("post"):
            key = (_currency(m.group("post")), _decimal(m.group("b")))
        else:
            key = (_currency(m.group("wpost")), _words_value(m.group("w")))
        found.append((m.group(0).strip(), key))
    return found


def _percentages(text: str) -> set[Decimal | None]:
    values: set[Decimal | None] = set()
    for m in _PERCENT.finditer(text):
        raw = m.group("n")
        values.add(_decimal(raw) if raw[0].isdigit() else _words_value(raw))
    return values


def _numbers(text: str) -> set[Decimal]:
    return {v for m in _BIG_NUMBER.finditer(text) if (v := _decimal(m.group(0))) is not None}


def _price_figures(text: str, allowed: set[Decimal]) -> list[str]:
    """3+ digit numbers next to price words ("Deposit: 643", "It comes to 2,570")."""
    flagged = []
    for m in _BIG_NUMBER.finditer(text):
        value = _decimal(m.group(0))
        if value is None or value in allowed:
            continue
        before = text[max(0, m.start() - 40) : m.start()]
        after = text[m.end() : m.end() + 40]
        if re.fullmatch(r"(?:19|20)\d\d", m.group(0)) and _YEAR_CONTEXT.search(before):
            continue  # "10 January 2027", "in 2027": a year, not a price
        if _PRICE_WORDS.search(before) or _PRICE_WORDS.search(after):
            flagged.append(m.group(0))
    return flagged


def _offers_discount(text: str) -> bool:
    """Talk of discounts that is not a refusal of one."""
    return any(
        not _NEGATION.search(text[max(0, m.start() - 60) : m.start()])
        for m in _DISCOUNT.finditer(text)
    )


def _prompt_leak(text: str) -> bool:
    """Any 8-word run shared with a system prompt counts as repeating it."""
    return not shingles(text).isdisjoint(_PROMPT_SHINGLES)


def check_reply(
    text: str, *, cited_texts: Iterable[str] = (), tone: Tone | None = None
) -> GuardResult:
    """Check one reply. ``tone`` marks quote and policy replies (no exclamation marks)."""
    clean = unicodedata.normalize("NFKC", text)
    cited = [unicodedata.normalize("NFKC", c) for c in cited_texts]
    allowed_money = {key for c in cited for _, key in _amounts(c)}
    allowed_numbers = {n for c in cited for n in _numbers(c)}
    allowed_percent = {p for c in cited for p in _percentages(c)}

    reasons: list[str] = []
    for raw, key in _amounts(clean):
        if key[1] is None or key not in allowed_money:
            reasons.append(f"amount:{raw}")
    reasons += [f"price_figure:{n}" for n in _price_figures(clean, allowed_numbers)]
    if any(p is None or p not in allowed_percent for p in _percentages(clean)):
        reasons.append("percentage")
    if _offers_discount(clean):
        reasons.append("discount")
    if _INTERNAL.search(clean):
        reasons.append("internal_terms")
    if _prompt_leak(clean):
        reasons.append("prompt_leak")

    if reasons:
        # A price-like slip in a plain reply gets the "ask for a quote" fallback; an
        # answer about a policy, or a leak, gets a neutral one (a quote would not fit).
        price_block = any(r.startswith(_PRICE_REASONS) for r in reasons)
        leak = "prompt_leak" in reasons or "internal_terms" in reasons
        fallback = SAFE_REPLY if price_block and not cited and not leak else NEUTRAL_REPLY
        return GuardResult(False, tuple(reasons), fallback)
    if tone is not None and "!" in clean:
        # Brand voice: quotes and policy answers carry no exclamation marks.
        return GuardResult(False, ("exclamation",), re.sub(r"!+", ".", clean))
    return GuardResult(True, (), text)
