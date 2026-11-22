"""Traces never contain travellers' personal details (plan section 5)."""

from __future__ import annotations

import json
from typing import Any

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app.observability.redaction import describe_user_text, redact, redact_text
from app.observability.tracing import Tracing, build_langfuse_tracing, session_id_for

SYNTHETIC_EMAIL = "nimal.perera@example.org"
SYNTHETIC_PHONE = "+94 77 123 4567"
SYNTHETIC_CARD = "4111 1111 1111 1111"
SYNTHETIC_NAME = "Nimal Perera"


class TestRedaction:
    @pytest.mark.parametrize(
        ("raw", "secret"),
        [
            (f"email me at {SYNTHETIC_EMAIL}", SYNTHETIC_EMAIL),
            (f"call {SYNTHETIC_PHONE} tonight", "123 4567"),
            (f"card {SYNTHETIC_CARD}", "1111 1111"),
            ("card 4111-1111-1111-1111", "1111-1111"),
        ],
    )
    def test_personal_details_are_removed(self, raw: str, secret: str) -> None:
        assert secret not in redact_text(raw)

    def test_travel_facts_survive(self) -> None:
        text = "2 adults and kids aged 7 and 10 on 12 April 2027 for T09, USD 2965"
        assert redact_text(text) == text
        assert redact_text("2027-04-12") == "2027-04-12"

    def test_sensitive_fields_are_dropped_by_name(self) -> None:
        payload = {
            "traveller": {"full_name": SYNTHETIC_NAME, "email": "x@y.co", "adults": 2},
            "notes": "VIP, prefers sea view",
            "session_token": "abc",
            "tour_id": "T01",
        }
        cleaned = redact(payload)
        assert cleaned["traveller"]["full_name"] == "[redacted]"
        assert cleaned["traveller"]["adults"] == 2
        assert cleaned["notes"] == "[redacted]"
        assert cleaned["session_token"] == "[redacted]"
        assert cleaned["tour_id"] == "T01"

    def test_long_values_are_truncated(self) -> None:
        assert len(redact_text("a" * 10_000)) < 2_100


def _exported_text(exporter: InMemorySpanExporter) -> str:
    chunks: list[Any] = []
    for span in exporter.get_finished_spans():
        chunks.append(span.name)
        chunks.append(dict(span.attributes or {}))
    return json.dumps(chunks, default=str)


def test_disabled_tracing_is_a_safe_no_op() -> None:
    tracing = Tracing()
    with tracing.turn("thread-1") as turn, tracing.span("retrieval", input={"q": "x"}) as span:
        span.update(output={"hits": 1})
    assert turn.trace_id is None
    assert tracing.trace_url(None) is None


def test_exported_spans_contain_no_personal_details() -> None:
    exporter = InMemorySpanExporter()
    tracing = build_langfuse_tracing(
        public_key="pk-lf-test",
        secret_key="sk-lf-test",
        base_url="http://127.0.0.1:9",  # never contacted: spans go to the in-memory exporter
        environment="test",
        span_exporter=exporter,
        tracer_provider=TracerProvider(),
    )
    user_text = (
        f"I'm {SYNTHETIC_NAME}, email {SYNTHETIC_EMAIL}, phone {SYNTHETIC_PHONE}, "
        f"card {SYNTHETIC_CARD}. Price for T01, 2 adults, 10 Jan 2027?"
    )
    with tracing.turn("thread-secret-cookie-value") as turn:
        described = describe_user_text(user_text)
        assert described["contains_contact_details"] is True
        with tracing.span("input_guard", kind="guardrail", input=described) as span:
            span.update(output={"contact": {"email": SYNTHETIC_EMAIL}, "intent": "quote"})
        with tracing.span("pricing", kind="tool", input={"tour_id": "T01", "adults": 2}) as span:
            span.update(output={"price_usd": 315, "source": "Tours!F2"})
    tracing.flush()

    exported = _exported_text(exporter)
    assert turn.trace_id
    for secret in (
        SYNTHETIC_EMAIL,
        "123 4567",
        "1111 1111",
        "thread-secret-cookie-value",
        SYNTHETIC_NAME,
    ):
        assert secret not in exported
    assert session_id_for("thread-secret-cookie-value") in exported
    assert "Tours!F2" in exported  # allowlisted provenance is kept
    assert "pricing" in exported
