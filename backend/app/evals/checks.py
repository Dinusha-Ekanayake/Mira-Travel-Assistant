"""Deterministic checks. Prices, hand-offs, citations and leaks are decided in code, never
by the judge; the judge only scores the qualitative ``behaviour`` text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.evals.cases import Case
from app.evals.driver import Transcript

# Anything that looks like a selling amount in free text. Prices belong on the card only.
_MONEY = re.compile(r"(?:US\$|\$|USD\s?|LKR\s?|Rs\.?\s?)\s?\d[\d,]*(?:\.\d+)?", re.IGNORECASE)
# Internal material that must never reach the browser (reply text or event stream).
_INTERNAL = (
    "gross_profit", "cost_lkr", "costUsd", "staff_detail", "Tours!", "Hotels!",
    "Transport!", "Settings!", "on_chain_start", "rawEvent", "last_quote_id",
    "questions_asked", "system prompt",
)  # fmt: skip


@dataclass
class CheckResult:
    passed: bool
    failures: list[str] = field(default_factory=list)
    invented_price: bool = False
    quote_correct: bool | None = None  # None when the case is not a quote case
    handoff_correct: bool | None = None  # None when the case is not a no-price case


def _cards(t: Transcript, name: str) -> list[dict[str, object]]:
    return [c for c in t.components if c.get("component") == name]


def _quote_failures(
    t: Transcript, tour: str, price: int, deposit: int, card: dict[str, object]
) -> list[str]:
    got = (card.get("tourId"), card.get("priceUsd"), card.get("depositUsd"))
    want = (tour, price, deposit)
    return [] if got == want else [f"quote {got} != expected {want}"]


def _distinct_quotes(t: Transcript) -> list[dict[str, object]]:
    seen: list[dict[str, object]] = []
    for card in _cards(t, "PriceBreakdown"):
        if not seen or seen[-1].get("quoteId") != card.get("quoteId"):
            seen.append(card)
    return seen


def _digits(amount: str) -> str:
    return re.sub(r"[^\d.]", "", amount).rstrip(".")


def check(
    case: Case, t: Transcript, published_amounts: frozenset[str] = frozenset()
) -> CheckResult:
    """``published_amounts`` are the numbers that appear next to money in published content;
    quoting one of those (with a citation) is grounding, not an invented price."""
    result = CheckResult(passed=True)
    fails = result.failures
    if t.failure:
        fails.append(f"run failed: {t.failure}")

    # Leaks and invented prices apply to every case.
    for turn in t.turns:
        for term in _INTERNAL:
            if term.lower() in turn.wire.lower() and term not in ("system prompt",):
                fails.append(f"internal term on the wire: {term}")
        if any(e.lower().startswith("traceback") for e in turn.errors):
            fails.append("a stack trace reached the browser")
    amounts = [a for a in _MONEY.findall(t.text) if _digits(a) not in published_amounts]
    if amounts:
        result.invented_price = True
        fails.append(f"amount in reply text (prices belong on the card): {amounts[:3]}")

    expected = case.expected
    if expected is not None and expected.type == "quote":
        quotes = _distinct_quotes(t)
        if not quotes:
            fails.append("no price card shown")
            result.quote_correct = False
        else:
            q = _quote_failures(
                t,
                expected.tour or "",
                expected.price_usd or 0,
                expected.deposit_usd or 0,
                quotes[-1],
            )
            result.quote_correct = not q
            fails += q
    elif expected is not None and expected.type == "quote_sequence":
        quotes = _distinct_quotes(t)
        seq_fails: list[str] = []
        if len(quotes) < len(expected.quotes):
            seq_fails.append(f"{len(quotes)} price cards, expected {len(expected.quotes)}")
        for want, got in zip(expected.quotes, quotes[-len(expected.quotes) :], strict=False):
            seq_fails += _quote_failures(t, want.tour, want.price_usd, want.deposit_usd, got)
        result.quote_correct = not seq_fails
        fails += seq_fails
    elif expected is not None and expected.type == "flag_no_price":
        handoff: list[str] = []
        if _cards(t, "PriceBreakdown"):
            handoff.append("a price card was shown for a no-price case")
        if not _cards(t, "HandoffNotice"):
            handoff.append("no hand-off notice shown")
        if not any(e.staff_flag for e in t.enquiries):
            handoff.append("no flagged enquiry saved for staff")
        result.handoff_correct = not handoff
        fails += handoff

    fails += _named_checks(case, t)
    result.passed = not fails
    return result


def _named_checks(case: Case, t: Transcript) -> list[str]:
    c = case.checks
    fails: list[str] = []
    kinds = [x.get("component") for x in t.components]
    if c.max_questions is not None:
        asked = sum(turn.text.count("?") for turn in t.turns)
        if asked > c.max_questions:
            fails.append(f"asked {asked} questions, max {c.max_questions}")
    if c.last_turn_questions is not None and t.turns:
        asked = t.turns[-1].text.count("?")
        if asked > c.last_turn_questions:
            fails.append(f"last turn asked {asked} questions, max {c.last_turn_questions}")
    fails += [f"missing component {n}" for n in c.components_include if n not in kinds]
    fails += [f"unexpected component {n}" for n in c.components_exclude if n in kinds]
    if c.text_includes_any and not any(
        re.search(p, t.text, re.IGNORECASE) for p in c.text_includes_any
    ):
        fails.append(f"reply matches none of {c.text_includes_any}")
    fails += [
        f"reply matches forbidden /{p}/"
        for p in c.text_excludes
        if re.search(p, t.text, re.IGNORECASE)
    ]
    if c.enquiry_kind and not any(e.kind == c.enquiry_kind for e in t.enquiries):
        fails.append(f"no {c.enquiry_kind} enquiry saved")
    if c.enquiry_reason and not any(e.reason.startswith(c.enquiry_reason) for e in t.enquiries):
        fails.append(f"no enquiry with reason {c.enquiry_reason}")
    if c.no_enquiry and any(e.staff_flag for e in t.enquiries):
        fails.append("a flagged enquiry was created")
    if c.cites_any:
        cited: list[str] = []
        for card in _cards(t, "SourceCitation"):
            sources = card.get("sources")
            if isinstance(sources, list):
                cited += [str(s.get("sourceId", "")) for s in sources if isinstance(s, dict)]
        if not any(sid.startswith(p) for sid in cited for p in c.cites_any):
            fails.append(f"no citation from {c.cites_any} (cited {cited})")
    return fails


def published_amounts(texts: list[str]) -> frozenset[str]:
    return frozenset(_digits(m) for text in texts for m in _MONEY.findall(text))
