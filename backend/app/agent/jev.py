"""Optional Jev judgment for an ambiguous tour match (plan section 7, off by default).

When the normal matcher finds several eligible published tours and no clear winner, Mira
may ask Jev (a bounded judgment model reached over MCP) to pick one. The contract:

- only sanitized trip preferences go out: known destination ids, length, trip and
  traveller type and party counts; never names, contact details, dates or the
  traveller's own words;
- the candidates are public summaries of published tours (title, length, category,
  destinations and the first sentence of the published overview);
- the answer must be one of a fixed choice set, the candidate ids plus ``abstain``;
- a timeout, an error, an abstention or any other answer leaves the normal matcher's
  result in place (the traveller is shown the choices, as without Jev).

Jev only breaks a tie between tours Mira already offers. Its answer never sets or
changes a price (prices come from the rate workbook, later, by code) and never
publishes anything. The endpoint's handshake and data-handling terms must be checked
before ``MIRA_JEV_ENABLED`` is turned on.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import Callable, Iterable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from app.config import Settings
from app.content.models import Document

logger = logging.getLogger("mira.jev")

ABSTAIN = "abstain"
MAX_CANDIDATES = 5
_SUMMARY_CHARS = 200
_TOUR_ID = re.compile(r"^T\d{2,3}$")
TASK = (
    "A traveller described the trip they want. Choose the one published tour that best "
    "fits their stated preferences, or answer 'abstain' if no option clearly fits better "
    "than the others. Answer with exactly one value from 'choices'."
)

Outcome = Literal["chosen", "abstain", "timeout", "error", "invalid"]


@dataclass(frozen=True)
class JevPreferences:
    """What Jev may know about the trip: categorical facts and counts only."""

    destinations: tuple[str, ...] = ()
    duration_days: int | None = None
    trip_type: str | None = None
    traveller_type: str | None = None
    adults: int | None = None
    children: int = 0

    @property
    def informative(self) -> bool:
        """Whether there is anything to judge on (otherwise Jev is not asked)."""
        return bool(self.destinations) or self.duration_days is not None


@dataclass(frozen=True)
class JevCandidate:
    """The public summary of one published tour."""

    tour_id: str
    title: str
    duration: str
    category: str | None
    destinations: tuple[str, ...]
    summary: str

    @classmethod
    def from_document(cls, doc: Document) -> JevCandidate:
        overview = next((s for s in doc.sections if s.heading == "Overview"), None)
        first = overview.text.replace("\n", " ").split(". ")[0].strip() if overview else ""
        return cls(
            tour_id=doc.doc_id,
            title=doc.title[:120],
            duration=(doc.duration or "")[:40],
            category=doc.category,
            destinations=tuple(doc.destinations),
            summary=first[:_SUMMARY_CHARS],
        )


@dataclass(frozen=True)
class JevDecision:
    outcome: Outcome
    choice: str | None = None  # a candidate tour id, only when outcome == "chosen"
    latency_ms: int = 0


class JevSession(Protocol):
    """The part of an MCP client session Mira uses."""

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any: ...


SessionFactory = Callable[[], AbstractAsyncContextManager[JevSession]]


def sanitize_preferences(
    *,
    destinations: Iterable[str],
    known_destinations: frozenset[str],
    duration_days: int | None,
    trip_type: str | None,
    traveller_type: str | None,
    adults: int | None,
    children: int,
) -> JevPreferences:
    """Keep only destination ids that published tours use; free text never leaves."""
    places = tuple(sorted({d for d in destinations if d in known_destinations}))
    return JevPreferences(
        destinations=places[:10],
        duration_days=duration_days if duration_days and 1 <= duration_days <= 60 else None,
        trip_type=trip_type,
        traveller_type=traveller_type,
        adults=min(adults, 100) if adults is not None and adults >= 0 else None,
        children=max(0, min(children, 50)),
    )


def build_payload(preferences: JevPreferences, candidates: list[JevCandidate]) -> dict[str, Any]:
    """The whole request: the task, sanitized preferences, public options and choices."""
    return {
        "task": TASK,
        "preferences": {
            "destinations": list(preferences.destinations),
            "duration_days": preferences.duration_days,
            "trip_type": preferences.trip_type,
            "traveller_type": preferences.traveller_type,
            "adults": preferences.adults,
            "children": preferences.children,
        },
        "options": [
            {
                "id": c.tour_id,
                "title": c.title,
                "duration": c.duration,
                "category": c.category,
                "destinations": list(c.destinations),
                "summary": c.summary,
            }
            for c in candidates
        ],
        "choices": [c.tour_id for c in candidates] + [ABSTAIN],
    }


def _answer_value(result: Any) -> str | None:
    """The single answer in a tool result, or None when there is not exactly one."""
    if getattr(result, "is_error", False):
        return None
    structured = getattr(result, "structured_content", None)
    if isinstance(structured, dict):
        for key in ("choice", "decision", "answer"):
            value = structured.get(key)
            if isinstance(value, str):
                return value
        return None
    if isinstance(structured, str):
        return structured
    texts = [
        str(getattr(block, "text", ""))
        for block in getattr(result, "content", None) or []
        if getattr(block, "type", None) == "text"
    ]
    if len(texts) != 1:
        return None
    text = texts[0].strip()
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return None
        value = data.get("choice") if isinstance(data, dict) else None
        return value if isinstance(value, str) else None
    return text


def parse_choice(result: Any, choices: list[str]) -> str | None:
    """A value from ``choices`` (a tour id or ``abstain``), or None for anything else."""
    value = _answer_value(result)
    if value is None:
        return None
    value = value.strip().strip("\"'.").strip()
    if value.lower() == ABSTAIN:
        return ABSTAIN
    upper = value.upper()
    return upper if upper in choices and _TOUR_ID.match(upper) else None


class JevClient:
    """Asks Jev once per ambiguous match; every failure is an ordinary fallback."""

    def __init__(self, *, connect: SessionFactory, tool: str, timeout_seconds: float) -> None:
        self._connect = connect
        self._tool = tool
        self._timeout = timeout_seconds

    async def choose(
        self, preferences: JevPreferences, candidates: list[JevCandidate]
    ) -> JevDecision:
        candidates = candidates[:MAX_CANDIDATES]
        payload = build_payload(preferences, candidates)
        choices: list[str] = payload["choices"]
        started = time.perf_counter()

        def done(outcome: Outcome, choice: str | None = None) -> JevDecision:
            return JevDecision(outcome, choice, int((time.perf_counter() - started) * 1000))

        try:
            result = await asyncio.wait_for(self._ask(payload), timeout=self._timeout)
        except TimeoutError:
            logger.info("Jev timed out; using the normal matcher")
            return done("timeout")
        except Exception as exc:  # any transport or protocol failure falls back
            logger.warning("Jev call failed (%s); using the normal matcher", type(exc).__name__)
            return done("error")
        choice = parse_choice(result, choices)
        if choice is None:
            return done("invalid")
        if choice == ABSTAIN:
            return done("abstain")
        return done("chosen", choice)

    async def _ask(self, payload: dict[str, Any]) -> Any:
        async with self._connect() as session:
            return await session.call_tool(self._tool, payload)


def build_jev(settings: Settings) -> JevClient | None:
    """The Jev client when enabled and given a URL; None otherwise (the default)."""
    if not settings.jev_enabled:
        return None
    if not settings.jev_url:
        logger.warning("MIRA_JEV_ENABLED is set without MIRA_JEV_URL: Jev stays off")
        return None
    url = settings.jev_url
    timeout = settings.jev_timeout_seconds

    def connect() -> AbstractAsyncContextManager[JevSession]:
        from mcp import Client  # imported only when Jev is actually used

        return Client(url, read_timeout_seconds=timeout)

    return JevClient(connect=connect, tool=settings.jev_tool, timeout_seconds=timeout)
