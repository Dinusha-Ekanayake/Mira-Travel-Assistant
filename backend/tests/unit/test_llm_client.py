"""The model client never raises into the graph and never sends banned parameters."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Any, Literal

import anthropic
import httpx
import pytest
from pydantic import BaseModel

from app.config import Settings
from app.llm.client import LLMClient, LLMFailure, _strict_schema


class Intent(BaseModel):
    intent: Literal["quote", "info"]
    adults: int | None


@dataclass
class _Block:
    text: str
    type: str = "text"


@dataclass
class _Usage:
    input_tokens: int = 10
    output_tokens: int = 5


@dataclass
class _Response:
    content: list[_Block]
    stop_reason: str = "end_turn"
    usage: _Usage = field(default_factory=_Usage)


class _FakeMessages:
    def __init__(self, outcome: Any) -> None:
        self.outcome = outcome
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


class _FakeClient:
    def __init__(self, outcome: Any) -> None:
        self.messages = _FakeMessages(outcome)


def _settings() -> Settings:
    return Settings(_env_file=None)  # type: ignore[call-arg]


def _call(outcome: Any) -> tuple[Any, _FakeClient]:
    fake = _FakeClient(outcome)
    client = LLMClient(_settings(), client=fake)
    result = asyncio.run(
        client.structured(
            name="router",
            route="fast",
            system="sys",
            messages=[{"role": "user", "content": "hi"}],
            output_model=Intent,
        )
    )
    return result, fake


def test_valid_structured_output() -> None:
    result, fake = _call(_Response([_Block('{"intent": "quote", "adults": 2}')]))
    assert result == Intent(intent="quote", adults=2)
    sent = fake.messages.calls[0]
    assert sent["model"] == _settings().model_fast
    assert sent["output_config"]["format"]["type"] == "json_schema"
    for banned in ("temperature", "top_p", "top_k", "tool_choice"):
        assert banned not in sent


@pytest.mark.parametrize(
    ("outcome", "reason"),
    [
        (_Response([_Block("")], stop_reason="refusal"), "refusal"),
        (_Response([_Block("not json")]), "invalid_output"),
        (_Response([_Block('{"intent": "book", "adults": 2}')]), "invalid_output"),
    ],
)
def test_bad_outputs_become_failures(outcome: Any, reason: str) -> None:
    result, _ = _call(outcome)
    assert isinstance(result, LLMFailure)
    assert result.reason == reason


def test_timeout_and_api_errors_become_failures() -> None:
    request = httpx.Request("POST", "https://example.invalid")
    result, _ = _call(anthropic.APITimeoutError(request=request))
    assert isinstance(result, LLMFailure)
    assert result.reason == "timeout"
    result, _ = _call(anthropic.APIConnectionError(request=request))
    assert isinstance(result, LLMFailure)
    assert result.reason == "api_error"


def test_missing_credentials_is_a_failure_not_an_error() -> None:
    settings = _settings().model_copy(
        update={"openrouter_api_key": None, "anthropic_api_key": None}
    )
    client = LLMClient(settings)
    assert client.configured is False
    result = asyncio.run(
        client.structured(
            name="router",
            route="fast",
            system="s",
            messages=[{"role": "user", "content": "x"}],
            output_model=Intent,
        )
    )
    assert isinstance(result, LLMFailure)
    assert result.reason == "not_configured"


def test_schema_is_closed_and_fully_required() -> None:
    schema = _strict_schema(Intent)
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == {"intent", "adults"}


def test_every_call_is_metered_with_tokens_and_outcome() -> None:
    from app.llm.usage import get_meter

    mark = get_meter().mark()
    _call(_Response([_Block('{"intent": "quote", "adults": 2}')]))
    _call(_Response([_Block("")], stop_reason="refusal"))
    records = get_meter().since(mark)
    # The refused fast call is retried once on the default route (and metered as such).
    assert [(r.call, r.outcome, r.fallback_from) for r in records] == [
        ("router", "ok", None),
        ("router", "refusal", None),
        ("router", "refusal", "fast"),
    ]
    assert (records[0].input_tokens, records[0].output_tokens) == (10, 5)
    assert records[0].model == _settings().model_fast
    assert records[2].model == _settings().model_default


class _Sequence:
    """An Anthropic client stand-in that answers each call with the next outcome."""

    def __init__(self, *outcomes: Any) -> None:
        self.outcomes = list(outcomes)
        self.calls: list[dict[str, Any]] = []
        self.messages = self

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _fallback_call(route: Any, *outcomes: Any) -> tuple[Any, _Sequence]:
    fake = _Sequence(*outcomes)
    client = LLMClient(_settings(), client=fake)
    result = asyncio.run(
        client.structured(
            name="router",
            route=route,
            system="sys",
            messages=[{"role": "user", "content": "hi"}],
            output_model=Intent,
        )
    )
    return result, fake


@pytest.mark.parametrize(
    "first",
    [
        anthropic.APITimeoutError(request=httpx.Request("POST", "https://example.invalid")),
        _Response([_Block("")], stop_reason="refusal"),
        _Response([_Block("not json")]),
    ],
)
def test_a_failed_fast_call_is_retried_once_on_default(first: Any) -> None:
    from app.llm.usage import get_meter

    mark = get_meter().mark()
    result, fake = _fallback_call(
        "fast", first, _Response([_Block('{"intent": "info", "adults": null}')])
    )
    assert result == Intent(intent="info", adults=None)
    assert [c["model"] for c in fake.calls] == [_settings().model_fast, _settings().model_default]
    records = get_meter().since(mark)
    assert records[-1].outcome == "ok"
    assert records[-1].fallback_from == "fast"


def test_default_route_is_not_retried_and_a_double_failure_is_a_failure() -> None:
    refusal = _Response([_Block("")], stop_reason="refusal")
    result, fake = _fallback_call("default", refusal)
    assert isinstance(result, LLMFailure)
    assert len(fake.calls) == 1
    result, fake = _fallback_call("fast", refusal, refusal)
    assert isinstance(result, LLMFailure)
    assert result.reason == "refusal"
    assert len(fake.calls) == 2


def test_generation_output_is_projected_not_dumped() -> None:
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    from app.agent.router import RouterOutput, trace_router_output
    from app.observability.tracing import build_langfuse_tracing, configure_tracing, get_tracing

    exporter = InMemorySpanExporter()
    tracing = build_langfuse_tracing(
        public_key="pk-lf-test-llm-client",
        secret_key="sk-lf-test",
        base_url="http://127.0.0.1:9",
        environment="test",
        span_exporter=exporter,
        tracer_provider=TracerProvider(),
    )
    secret = "the week after my sister Amaya's wedding in Galle"
    body = {
        "intent": "quote", "tour_id": "T01", "trip_type": None, "traveller_type": None,
        "adults": 2, "adults_change": None, "child_ages": [], "children_without_ages": None,
        "date_text": secret, "destinations": ["amaya's village"], "duration_days": None,
        "question": f"Is it near {secret}?", "requested_experience": "Amaya's wedding party",
        "rule_change_request": False,
    }  # fmt: skip
    previous = get_tracing()
    configure_tracing(tracing)
    try:
        client = LLMClient(_settings(), client=_FakeClient(_Response([_Block(json.dumps(body))])))
        with tracing.turn("thread-1"):
            result = asyncio.run(
                client.structured(
                    name="router",
                    route="fast",
                    system="sys",
                    messages=[{"role": "user", "content": "x"}],
                    output_model=RouterOutput,
                    trace_output=trace_router_output,
                )
            )
        tracing.flush()
    finally:
        configure_tracing(previous)
    assert isinstance(result, RouterOutput)
    exported = json.dumps(
        [dict(s.attributes or {}) for s in exporter.get_finished_spans()], default=str
    )
    assert "Amaya" not in exported
    assert "wedding" not in exported
    assert "has_date" in exported  # the projection was recorded instead


def _complex_call(complex_route: str, *outcomes: Any) -> tuple[Any, _Sequence]:
    fake = _Sequence(*outcomes)
    settings = _settings().model_copy(update={"model_complex_route": complex_route})
    client = LLMClient(settings, client=fake)
    result = asyncio.run(
        client.structured(
            name="grounded_answer",
            route="complex",
            system="sys",
            messages=[{"role": "user", "content": "hi"}],
            output_model=Intent,
        )
    )
    return result, fake


def test_complex_route_defaults_to_the_default_model() -> None:
    assert _settings().model_complex_route == "default"
    result, fake = _complex_call("default", _Response([_Block('{"intent": "info", "adults": 1}')]))
    assert result == Intent(intent="info", adults=1)
    assert [c["model"] for c in fake.calls] == [_settings().model_default]
    assert LLMClient(_settings(), client=fake).model_for("complex") == _settings().model_default


def test_complex_route_can_use_the_strong_model() -> None:
    result, fake = _complex_call("strong", _Response([_Block('{"intent": "info", "adults": 1}')]))
    assert result == Intent(intent="info", adults=1)
    assert [c["model"] for c in fake.calls] == [_settings().model_strong]


@pytest.mark.parametrize(
    "first",
    [
        anthropic.APITimeoutError(request=httpx.Request("POST", "https://example.invalid")),
        _Response([_Block("")], stop_reason="refusal"),
        _Response([_Block("not json")]),
    ],
)
def test_a_failed_strong_complex_call_falls_back_to_default(first: Any) -> None:
    from app.llm.usage import get_meter

    mark = get_meter().mark()
    result, fake = _complex_call(
        "strong", first, _Response([_Block('{"intent": "quote", "adults": 2}')])
    )
    assert result == Intent(intent="quote", adults=2)
    assert [c["model"] for c in fake.calls] == [_settings().model_strong, _settings().model_default]
    records = get_meter().since(mark)
    assert [(r.model, r.fallback_from) for r in records][-2:] == [
        (_settings().model_strong, None),
        (_settings().model_default, "strong"),
    ]


def test_strong_by_name_is_not_retried() -> None:
    refusal = _Response([_Block("")], stop_reason="refusal")
    result, fake = _fallback_call("strong", refusal)
    assert isinstance(result, LLMFailure)
    assert len(fake.calls) == 1


def test_complex_route_setting_is_validated() -> None:
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        Settings(_env_file=None, model_complex_route="opus")  # type: ignore[call-arg]
