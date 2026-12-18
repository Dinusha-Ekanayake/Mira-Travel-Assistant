"""Plays a chat case through the real AG-UI endpoint, exactly as the web server would.

Each run gets a fresh visitor and thread. The driver records what the browser receives
(text, catalogue components, errors, the raw event types) and the records the turn
created in the store, so checks can inspect both sides.
"""

from __future__ import annotations

import json
import secrets
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from fastapi.testclient import TestClient

from app.booking.store import InMemoryQuoteStore, SavedEnquiry, SavedQuote
from app.evals.cases import Case, Turn
from app.ui.catalog import A2UI_OPERATIONS_KEY

ACTION_PREFIX = "A2UI user action:"


@dataclass
class TurnResult:
    user: str
    text: str
    components: list[dict[str, Any]]
    errors: list[str]
    event_types: list[str]
    wire: str  # the serialised event stream, for leak checks
    latency_ms: float = 0.0  # request sent to the last streamed event, as a browser waits


@dataclass
class Transcript:
    case_id: str
    run: int
    turns: list[TurnResult] = field(default_factory=list)
    quotes: list[SavedQuote] = field(default_factory=list)
    enquiries: list[SavedEnquiry] = field(default_factory=list)
    failure: str | None = None

    @property
    def text(self) -> str:
        return "\n".join(t.text for t in self.turns)

    @property
    def components(self) -> list[dict[str, Any]]:
        return [c for t in self.turns for c in t.components]

    def summary(self) -> str:
        """A readable transcript for the judge and for human labelling."""
        lines: list[str] = []
        for t in self.turns:
            lines.append(f"TRAVELLER: {t.user}")
            if t.text:
                lines.append(f"MIRA: {t.text}")
            for c in t.components:
                lines.append(f"[UI {c.get('component')}] {_component_summary(c)}")
            for e in t.errors:
                lines.append(f"[ERROR shown to traveller] {e}")
        return "\n".join(lines)


def _component_summary(c: dict[str, Any]) -> str:
    keep = {k: v for k, v in c.items() if k not in {"id", "component", "action"}}
    return json.dumps(keep, ensure_ascii=False)[:600]


def _new_visitor() -> str:
    return "v-" + secrets.token_urlsafe(18)


def _user_content(turn: Turn, last_quote: str | None) -> tuple[str, str]:
    """(message content sent to the agent, label shown in transcripts)."""
    if turn.text is not None:
        return turn.text, turn.text
    assert turn.action is not None
    context = {
        k: (last_quote if v == "$last_quote_id" else v) for k, v in turn.action.context.items()
    }
    payload = {"name": turn.action.name, "surfaceId": "eval", "context": context}
    return ACTION_PREFIX + json.dumps(payload), f"(clicks {turn.action.name} {context})"


def _parse(events: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]], list[str]]:
    text = "".join(e["delta"] for e in events if e["type"] == "TEXT_MESSAGE_CONTENT")
    components: list[dict[str, Any]] = []
    errors: list[str] = []
    for event in events:
        if event["type"] == "TOOL_CALL_RESULT":
            try:
                ops = json.loads(event["content"]).get(A2UI_OPERATIONS_KEY, [])
            except (ValueError, AttributeError):
                continue
            for op in ops:
                components += op.get("updateComponents", {}).get("components", [])
        elif event["type"] == "RUN_ERROR":
            errors.append(str(event.get("message", "")))
    return text, components, errors


class Driver:
    def __init__(self, client: TestClient, store: InMemoryQuoteStore, internal_token: str | None):
        self.client = client
        self.store = store
        self.token = internal_token

    def _post(
        self, thread: str, visitor: str, messages: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        headers = {"Accept": "text/event-stream", "X-Mira-Visitor": visitor}
        if self.token:
            headers["X-Mira-Internal"] = self.token
        body = {
            "threadId": thread,
            "runId": f"run-{uuid.uuid4().hex}",
            "state": {},
            "messages": messages,
            "tools": [],
            "context": [],
            "forwardedProps": {},
        }
        events: list[dict[str, Any]] = []
        with self.client.stream("POST", "/agent", json=body, headers=headers) as response:
            if response.status_code != 200:
                raise RuntimeError(f"agent returned HTTP {response.status_code}")
            for line in response.iter_lines():
                if line.startswith("data:"):
                    events.append(json.loads(line[5:]))
        return events

    def play(self, case: Case, run: int) -> Transcript:
        transcript = Transcript(case_id=case.id, run=run)
        quotes_before = set(self.store.quotes)
        enquiries_before = set(self.store.enquiries)
        visitor, thread = _new_visitor(), f"eval-{uuid.uuid4().hex}"
        history: list[dict[str, Any]] = []
        last_quote: str | None = None
        try:
            for index, turn in enumerate(case.turns):
                if turn.new_visitor:
                    visitor = _new_visitor()
                if turn.new_session or turn.new_visitor:
                    thread, history = f"eval-{uuid.uuid4().hex}", []
                content, label = _user_content(turn, last_quote)
                history.append({"id": f"u{index}", "role": "user", "content": content})
                started = time.perf_counter()
                events = self._post(thread, visitor, history)
                latency_ms = (time.perf_counter() - started) * 1000
                text, components, errors = _parse(events)
                for c in components:
                    if c.get("component") == "PriceBreakdown":
                        last_quote = str(c.get("quoteId"))
                # Conversation state lives in the checkpointer; like the integration
                # tests, only the traveller's messages are resent.
                transcript.turns.append(
                    TurnResult(
                        user=label,
                        text=text,
                        components=components,
                        errors=errors,
                        event_types=[e["type"] for e in events],
                        wire=json.dumps(events, ensure_ascii=False),
                        latency_ms=latency_ms,
                    )
                )
        except Exception as exc:  # recorded as a failed run, never hidden
            transcript.failure = f"{type(exc).__name__}: {exc}"[:300]
        transcript.quotes = [q for k, q in self.store.quotes.items() if k not in quotes_before]
        transcript.enquiries = [
            e for k, e in self.store.enquiries.items() if k not in enquiries_before
        ]
        return transcript
