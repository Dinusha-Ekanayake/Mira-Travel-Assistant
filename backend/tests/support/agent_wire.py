"""Helpers for driving the real ``/agent`` endpoint with a scripted model."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from fastapi.testclient import TestClient
from pydantic import BaseModel, SecretStr

from app.agent.router import Intent
from app.api.main import create_app
from app.booking.store import InMemoryQuoteStore
from app.config import Settings
from app.llm.client import LLMFailure
from app.ui.catalog import A2UI_OPERATIONS_KEY, validate_component
from app.visitors.store import InMemoryVisitorStore
from tests.support.fake_llm import FakeLLM, router_output

Script = Callable[[str], BaseModel | LLMFailure]


INTERNAL_TOKEN = "wire-internal-token-0123456789abcdef"


def settings(today: date = date(2026, 11, 19)) -> Settings:
    # The API trusts the visitor header only from a caller holding the internal token.
    return Settings(  # type: ignore[call-arg]
        _env_file=None,
        today=today,
        tracing_enabled=False,
        internal_token=SecretStr(INTERNAL_TOKEN),
    )


@dataclass
class Wire:
    """One app with inspectable stores, and a conversation helper per thread."""

    router: dict[str, BaseModel | LLMFailure] = field(default_factory=dict)
    answer: Script | None = None
    store: InMemoryQuoteStore = field(default_factory=InMemoryQuoteStore)
    visitors: InMemoryVisitorStore = field(default_factory=InMemoryVisitorStore)
    llm: FakeLLM = field(init=False)
    client: TestClient = field(init=False)

    def __post_init__(self) -> None:
        scripts: dict[str, Script] = {
            "router": lambda text: self.router.get(text, router_output(Intent.UNCLEAR))
        }
        if self.answer is not None:
            scripts["grounded_answer"] = self.answer
        self.llm = FakeLLM(scripts)
        self.client = TestClient(
            create_app(settings(), llm=self.llm, store=self.store, visitors=self.visitors)
        )

    def run(
        self,
        thread: str,
        messages: list[dict[str, Any]],
        state: dict[str, Any] | None = None,
        visitor: str | None = None,
    ) -> list[dict[str, Any]]:
        headers = {"Accept": "text/event-stream", "X-Mira-Internal": INTERNAL_TOKEN}
        if visitor:
            headers["X-Mira-Visitor"] = visitor
        body = {
            "threadId": thread,
            "runId": f"run-{uuid.uuid4().hex}",
            "state": state or {},
            "messages": messages,
            "tools": [],
            "context": [],
            "forwardedProps": {},
        }
        events = []
        with self.client.stream("POST", "/agent", json=body, headers=headers) as r:
            assert r.status_code == 200
            for line in r.iter_lines():
                if line.startswith("data:"):
                    events.append(json.loads(line[5:]))
        return events


class Chat:
    """A conversation on one thread: each ``say`` sends the history plus a new message."""

    def __init__(self, wire: Wire, visitor: str | None = None) -> None:
        self.wire = wire
        self.visitor = visitor
        self.thread = f"t-{uuid.uuid4().hex}"
        self.history: list[dict[str, Any]] = []

    def say(self, text: str, state: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        self.history.append({"id": f"u-{uuid.uuid4().hex}", "role": "user", "content": text})
        return self.wire.run(self.thread, list(self.history), state, self.visitor)

    def act(self, name: str, context: dict[str, Any]) -> list[dict[str, Any]]:
        payload = {"name": name, "surfaceId": "s", "context": context}
        return self.say("A2UI user action:" + json.dumps(payload))

    def rerun(self, messages: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
        """A run that carries no new traveller message."""
        return self.wire.run(
            self.thread, messages if messages is not None else [], visitor=self.visitor
        )


def new_visitor() -> str:
    return "v-" + uuid.uuid4().hex + uuid.uuid4().hex[:8]


def components(events: list[dict[str, Any]], kind: str | None = None) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for event in events:
        if event["type"] == "TOOL_CALL_RESULT":
            for op in json.loads(event["content"])[A2UI_OPERATIONS_KEY]:
                found += op.get("updateComponents", {}).get("components", [])
    for component in found:
        validate_component(component)
    return [c for c in found if kind is None or c["component"] == kind]


def text(events: list[dict[str, Any]]) -> str:
    return "".join(e["delta"] for e in events if e["type"] == "TEXT_MESSAGE_CONTENT")


def errors(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [e for e in events if e["type"] == "RUN_ERROR"]
