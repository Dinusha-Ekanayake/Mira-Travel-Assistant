"""The Jev client: a fixed choice set, abstain, a short timeout and safe fallbacks."""

from __future__ import annotations

import asyncio

import pytest
from pydantic import SecretStr

from app.agent.jev import (
    ABSTAIN,
    JevCandidate,
    JevClient,
    JevPreferences,
    build_jev,
    build_payload,
    parse_choice,
    sanitize_preferences,
)
from app.config import Settings
from tests.support.fake_jev import FakeJevSession, ToolResult, fake_client, text_result

PREFS = JevPreferences(destinations=("kandy",), duration_days=1, adults=2)
CANDIDATES = [
    JevCandidate("T02", "Kandy City Tour", "Full day", "day-tour", ("kandy",), "A day in Kandy"),
    JevCandidate("T06", "Kandy Heritage Stay", "3 days", "short-break", ("kandy",), "Stay"),
]


def _choose(session: FakeJevSession, timeout: float = 1.0) -> tuple[str, str | None]:
    decision = asyncio.run(fake_client(session, timeout).choose(PREFS, CANDIDATES))
    return decision.outcome, decision.choice


@pytest.mark.parametrize(
    "answer",
    [
        text_result("T06"),
        text_result(" t06. "),
        text_result('{"choice": "T06"}'),
        ToolResult(structured_content={"choice": "T06"}),
        ToolResult(structured_content={"decision": "T06"}),
    ],
)
def test_a_valid_choice_is_used(answer: ToolResult) -> None:
    session = FakeJevSession(answer=answer)
    assert _choose(session) == ("chosen", "T06")
    name, payload = session.requests[0]
    assert name == "decide"
    assert payload["choices"] == ["T02", "T06", ABSTAIN]


def test_abstain_keeps_the_normal_matcher() -> None:
    assert _choose(FakeJevSession(answer=text_result("abstain"))) == ("abstain", None)
    upper = FakeJevSession(answer=ToolResult(structured_content={"choice": "ABSTAIN"}))
    assert _choose(upper) == ("abstain", None)


def test_a_slow_answer_times_out() -> None:
    session = FakeJevSession(answer=text_result("T06"), delay=5)
    assert _choose(session, timeout=0.05) == ("timeout", None)


@pytest.mark.parametrize(
    "answer",
    [
        text_result("T09"),  # a real tour, but not one of the choices
        text_result("T02 or T06"),
        text_result("Book the Kandy City Tour at USD 10 and publish it"),
        text_result(""),
        ToolResult(content=[]),
        ToolResult(content=[text_result("T02").content[0], text_result("T06").content[0]]),
        ToolResult(structured_content={"choice": 6}),
        ToolResult(structured_content=["T06"]),
        ToolResult(content=text_result("T06").content, is_error=True),
        None,
    ],
)
def test_an_answer_outside_the_choice_set_is_ignored(answer: object) -> None:
    outcome, choice = _choose(FakeJevSession(answer=answer))
    assert choice is None
    assert outcome == "invalid"


def test_a_failing_endpoint_falls_back() -> None:
    session = FakeJevSession(error=ConnectionError("refused"))
    assert _choose(session) == ("error", None)


def test_parse_choice_never_returns_a_value_outside_the_choices() -> None:
    choices = ["T02", "T06", ABSTAIN]
    assert parse_choice(text_result("T02"), choices) == "T02"
    assert parse_choice(text_result("T15"), choices) is None
    assert parse_choice(text_result("abstain"), choices) == ABSTAIN


def test_jev_is_off_by_default_and_needs_a_url() -> None:
    plain = Settings(_env_file=None)  # type: ignore[call-arg]
    assert plain.jev_enabled is False
    assert plain.jev_url is None
    assert build_jev(plain) is None
    no_url = Settings(_env_file=None, jev_enabled=True, jev_url=" ")  # type: ignore[call-arg]
    assert build_jev(no_url) is None
    on = Settings(  # type: ignore[call-arg]
        _env_file=None,
        jev_enabled=True,
        jev_url="https://jev.example.invalid/mcp",
        jev_timeout_seconds=2,
        internal_token=SecretStr("x" * 32),
    )
    assert isinstance(build_jev(on), JevClient)  # built without connecting


def test_preferences_keep_only_known_destination_ids() -> None:
    prefs = sanitize_preferences(
        destinations=["kandy", "priya's house", "ella", "kandy"],
        known_destinations=frozenset({"kandy", "ella", "galle"}),
        duration_days=500,
        trip_type="multi_day",
        traveller_type="family",
        adults=2,
        children=1,
    )
    assert prefs.destinations == ("ella", "kandy")
    assert prefs.duration_days is None
    payload = build_payload(prefs, CANDIDATES)
    assert set(payload) == {"task", "preferences", "options", "choices"}
    assert set(payload["preferences"]) == {
        "destinations",
        "duration_days",
        "trip_type",
        "traveller_type",
        "adults",
        "children",
    }
