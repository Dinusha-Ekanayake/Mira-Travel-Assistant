"""BM25 search over public sections, with policy-topic routing.

The catalogue is small (about 100 sections), so an in-process index is exact, fast and
needs no extra service. Policy questions are routed to the authoritative policy page so
that newer company terms outrank older tour copy.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Sequence

from app.content.models import DocType, SearchHit, Section

_TOKEN = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    [
        "a",
        "about",
        "an",
        "and",
        "any",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "do",
        "does",
        "for",
        "from",
        "have",
        "how",
        "i",
        "in",
        "is",
        "it",
        "me",
        "my",
        "of",
        "on",
        "or",
        "our",
        "so",
        "that",
        "the",
        "their",
        "there",
        "this",
        "to",
        "us",
        "we",
        "what",
        "when",
        "where",
        "which",
        "who",
        "will",
        "with",
        "you",
        "your",
        "tell",
        "much",
        "price",
        "cost",
        "costs",
        "tour",
        "tours",
        "trip",
        "trips",
        "day",
        "sri",
        "lanka",
    ]
)
# Topic words (after ``_stem``) that should route to the authoritative policy page.
POLICY_TOPICS: dict[str, str] = {
    "cancel": "P02",
    "refund": "P02",
    "deposit": "P01",
    "pay": "P01",
    "balance": "P01",
    "child": "P03",
    "infant": "P03",
    "baby": "P03",
    "toddler": "P03",
    "diet": "P04",
    "vegetarian": "P04",
    "vegan": "P04",
    "halal": "P04",
    "allergy": "P04",
    "gluten": "P04",
}
# Word families folded to one term in queries and sections alike, so "canceled",
# "cancelled" and "cancellation" all meet, and "paid" finds the payment page.
_FAMILY_PREFIXES = ("cancel", "refund", "deposit", "diet")
_IRREGULAR = {
    "paid": "pay",
    "paying": "pay",
    "payment": "pay",
    "payable": "pay",
    "children": "child",
    "childrens": "child",
    "kid": "child",
    "kids": "child",
    "babies": "baby",
    "allergies": "allergy",
    "allergic": "allergy",
}
# Phrases that name a topic without its usual word.
_PHRASES = ((re.compile(r"\bmoney back\b|\breimburse"), "refund"),)
_POLICY_BOOST = 2.5
_K1, _B = 1.5, 0.75


def _stem(token: str) -> str:
    if token in _IRREGULAR:
        return _IRREGULAR[token]
    family = next((f for f in _FAMILY_PREFIXES if token.startswith(f)), None)
    if family is not None:
        return family
    if len(token) > 4 and token.endswith("ies"):
        token = token[:-3] + "y"
    elif len(token) > 4 and token.endswith("s") and not token.endswith("ss"):
        token = token[:-1]
    return _IRREGULAR.get(token, token)


def tokenize(text: str) -> list[str]:
    lowered = text.lower()
    tokens = [_stem(t) for t in _TOKEN.findall(lowered)]
    tokens += [term for pattern, term in _PHRASES if pattern.search(lowered)]
    return [t for t in tokens if t not in _STOPWORDS]


def _document_text(section: Section) -> str:
    # Title and heading are repeated to weight them above body text.
    return f"{section.doc_title} {section.doc_title} {section.heading} {section.text}"


class SectionIndex:
    def __init__(self, sections: Sequence[Section]) -> None:
        self._sections = list(sections)
        self._terms = [Counter(tokenize(_document_text(s))) for s in self._sections]
        self._lengths = [sum(t.values()) for t in self._terms]
        self._avg_len = (sum(self._lengths) / len(self._lengths)) if self._lengths else 0.0
        df: Counter[str] = Counter()
        for terms in self._terms:
            df.update(terms.keys())
        n = len(self._sections)
        self._idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def _bm25(self, index: int, query: list[str]) -> float:
        terms, length = self._terms[index], self._lengths[index]
        score = 0.0
        for token in query:
            freq = terms.get(token, 0)
            if freq:
                norm = freq + _K1 * (1 - _B + _B * length / (self._avg_len or 1))
                score += self._idf.get(token, 0.0) * freq * (_K1 + 1) / norm
        return score

    def search(
        self, query: str, *, limit: int = 8, include_anecdotes: bool = False
    ) -> list[SearchHit]:
        tokens = tokenize(query)
        if not tokens:
            return []
        routed = {POLICY_TOPICS[t] for t in tokens if t in POLICY_TOPICS}
        hits = []
        for i, section in enumerate(self._sections):
            if section.is_anecdote and not include_anecdotes:
                continue
            score = self._bm25(i, tokens)
            if score <= 0:
                continue
            if section.doc_id in routed and section.doc_type is not DocType.TOUR:
                score *= _POLICY_BOOST
            hits.append(
                SearchHit(
                    doc_id=section.doc_id,
                    section_id=section.section_id,
                    score=round(score, 4),
                    section=section,
                )
            )
        hits.sort(key=lambda h: (-h.score, h.section_id))
        return hits[:limit]
