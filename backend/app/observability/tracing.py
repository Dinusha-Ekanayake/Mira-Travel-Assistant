"""Tracing façade over Langfuse.

- One root ``traveller-turn`` trace per turn; services add typed child spans.
- Spans carry only allowlisted structured fields, redacted again by Langfuse's mask.
- No LangChain auto-instrumentation: it would export whole node state (costs, raw chat).
- Without Langfuse keys (unit tests, evaluation without credentials) every call is a
  no-op and ``trace_id`` is None, so callers record "no trace link" instead of failing.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Literal

from app.observability.redaction import langfuse_mask, redact

logger = logging.getLogger("mira.tracing")

SpanKind = Literal["span", "tool", "retriever", "chain", "guardrail", "agent"]


@dataclass
class SpanHandle:
    """Lets a caller attach output and metadata to the span it opened."""

    _observation: Any = None
    trace_id: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def update(
        self,
        *,
        output: Any = None,
        metadata: dict[str, Any] | None = None,
        level: Literal["DEFAULT", "WARNING", "ERROR"] | None = None,
    ) -> None:
        if self._observation is None:
            return
        kwargs: dict[str, Any] = {}
        if output is not None:
            kwargs["output"] = redact(output)
        if metadata:
            kwargs["metadata"] = redact(metadata)
        if level:
            kwargs["level"] = level
        if kwargs:
            self._observation.update(**kwargs)


def session_id_for(thread_id: str) -> str:
    """Opaque, non-reversible session id for grouping a conversation's traces."""
    return "s-" + hashlib.sha256(thread_id.encode("utf-8")).hexdigest()[:20]


class Tracing:
    def __init__(
        self,
        client: Any | None = None,
        environment: str = "dev",
        *,
        ui_url: str | None = None,
        project_id: str = "mira",
    ) -> None:
        self._client = client
        self._environment = environment
        self._ui_url = ui_url.rstrip("/") if ui_url else None
        self._project_id = project_id

    @property
    def enabled(self) -> bool:
        return self._client is not None

    @contextmanager
    def turn(
        self, thread_id: str, *, channel: str = "web", name: str = "traveller-turn"
    ) -> Iterator[SpanHandle]:
        """One root trace per traveller turn, or per standalone MCP tool call."""
        if self._client is None:
            yield SpanHandle()
            return
        from langfuse import propagate_attributes

        with (
            self._client.start_as_current_observation(
                name=name, as_type="agent", metadata={"channel": channel}
            ) as root,
            propagate_attributes(
                session_id=session_id_for(thread_id),
                trace_name=name,
                tags=[channel, self._environment],
            ),
        ):
            yield SpanHandle(root, trace_id=self._client.get_current_trace_id())

    @contextmanager
    def span(
        self,
        name: str,
        *,
        kind: SpanKind = "span",
        input: Any = None,
        metadata: dict[str, Any] | None = None,
    ) -> Iterator[SpanHandle]:
        if self._client is None:
            yield SpanHandle()
            return
        with self._client.start_as_current_observation(
            name=name,
            as_type=kind,
            input=redact(input),
            metadata=redact(metadata) if metadata else None,
        ) as obs:
            yield SpanHandle(obs, trace_id=self._client.get_current_trace_id())

    @contextmanager
    def generation(
        self,
        name: str,
        *,
        model: str,
        input: Any = None,
        metadata: dict[str, Any] | None = None,
    ) -> Iterator[SpanHandle]:
        """A model call. Record usage on the handle with ``update_usage``."""
        if self._client is None:
            yield SpanHandle()
            return
        with self._client.start_as_current_observation(
            name=name,
            as_type="generation",
            model=model,
            input=redact(input),
            metadata=redact(metadata) if metadata else None,
        ) as obs:
            yield SpanHandle(obs, trace_id=self._client.get_current_trace_id())

    def record_usage(self, handle: SpanHandle, *, input_tokens: int, output_tokens: int) -> None:
        if handle._observation is not None:
            handle._observation.update(
                usage_details={"input": input_tokens, "output": output_tokens}
            )

    def current_trace_id(self) -> str | None:
        return self._client.get_current_trace_id() if self._client is not None else None

    def trace_url(self, trace_id: str | None) -> str | None:
        """A link a person can open (the UI address, not the in-cluster API address)."""
        if self._client is None or not trace_id:
            return None
        if self._ui_url:
            return f"{self._ui_url}/project/{self._project_id}/traces/{trace_id}"
        url: str | None = self._client.get_trace_url(trace_id=trace_id)
        return url

    def flush(self) -> None:
        if self._client is not None:
            self._client.flush()


_tracing = Tracing()


def get_tracing() -> Tracing:
    return _tracing


def configure_tracing(tracing: Tracing) -> None:
    global _tracing
    _tracing = tracing


def build_langfuse_tracing(
    *,
    public_key: str,
    secret_key: str,
    base_url: str,
    environment: str,
    ui_url: str | None = None,
    project_id: str = "mira",
    span_exporter: Any = None,
    tracer_provider: Any = None,
) -> Tracing:
    from langfuse import Langfuse

    kwargs: dict[str, Any] = {
        "public_key": public_key,
        "secret_key": secret_key,
        "base_url": base_url,
        "environment": environment,
        "mask": langfuse_mask,
    }
    if span_exporter is not None:
        kwargs["span_exporter"] = span_exporter
    if tracer_provider is not None:
        kwargs["tracer_provider"] = tracer_provider
    client = Langfuse(**kwargs)
    logger.info("Langfuse tracing enabled (%s)", base_url)
    return Tracing(client, environment, ui_url=ui_url, project_id=project_id)
