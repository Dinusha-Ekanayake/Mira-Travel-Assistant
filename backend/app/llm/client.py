"""Claude access for Mira (Anthropic SDK; OpenRouter's Anthropic-compatible endpoint).

Rules from the plan (section 2), enforced here so no node can break them:
- no sampling parameters (``temperature`` etc.) and no forced ``tool_choice``;
- structured output through ``output_config.format`` with a JSON schema, then
  validated again with Pydantic (the model output is untrusted input);
- a refusal, timeout, API error or invalid output never raises into the graph: it
  returns ``LLMFailure`` so the caller can give a safe, scripted reply instead;
- every call is a Langfuse generation span with model id and token usage, and its
  input is described (sizes and schema), never the raw prompt with traveller text.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from typing import Any, Literal, TypeVar

import anthropic
from pydantic import BaseModel, ValidationError

from app.config import Settings
from app.llm.usage import UsageRecord, get_meter
from app.observability.tracing import get_tracing

logger = logging.getLogger("mira.llm")

Route = Literal["fast", "default", "strong"]
T = TypeVar("T", bound=BaseModel)


@dataclass(frozen=True)
class LLMFailure:
    reason: Literal["refusal", "timeout", "api_error", "invalid_output", "not_configured"]
    detail: str


def _strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Pydantic JSON schema made acceptable for structured outputs (closed objects)."""
    schema = model.model_json_schema()

    def close(node: Any) -> None:
        if isinstance(node, dict):
            if node.get("type") == "object":
                node.setdefault("additionalProperties", False)
                props = node.get("properties", {})
                node["required"] = list(props)
            for value in node.values():
                close(value)
        elif isinstance(node, list):
            for value in node:
                close(value)

    close(schema)
    return schema


class LLMClient:
    def __init__(self, settings: Settings, client: Any | None = None) -> None:
        self._models: dict[Route, str] = {
            "fast": settings.model_fast,
            "default": settings.model_default,
            "strong": settings.model_strong,
        }
        self._client: Any = client if client is not None else self._build_client(settings)

    @staticmethod
    def _build_client(settings: Settings) -> anthropic.AsyncAnthropic | None:
        common: dict[str, Any] = {
            "timeout": settings.llm_timeout_seconds,
            "max_retries": settings.llm_max_retries,
        }
        if settings.openrouter_api_key is not None:
            return anthropic.AsyncAnthropic(
                base_url=settings.llm_base_url,
                auth_token=settings.openrouter_api_key.get_secret_value(),
                api_key=None,
                **common,
            )
        if settings.anthropic_api_key is not None:
            return anthropic.AsyncAnthropic(
                api_key=settings.anthropic_api_key.get_secret_value(), **common
            )
        return None

    @property
    def configured(self) -> bool:
        return self._client is not None

    def model_for(self, route: Route) -> str:
        return self._models[route]

    async def structured(
        self,
        *,
        name: str,
        route: Route,
        system: str,
        messages: list[dict[str, Any]],
        output_model: type[T],
        max_tokens: int = 2_000,
        trace_input: dict[str, Any] | None = None,
    ) -> T | LLMFailure:
        """Ask for JSON matching ``output_model``; return the validated object or a failure."""
        if self._client is None:
            return LLMFailure("not_configured", "no model credentials configured")
        model = self._models[route]
        tracing = get_tracing()
        started = time.perf_counter()
        usage_counts = [0, 0]

        def meter(outcome: str) -> None:
            get_meter().record(
                UsageRecord(
                    call=name,
                    model=model,
                    input_tokens=usage_counts[0],
                    output_tokens=usage_counts[1],
                    latency_ms=int((time.perf_counter() - started) * 1000),
                    outcome=outcome,
                )
            )

        with tracing.generation(
            name, model=model, input=trace_input or {"messages": len(messages)}
        ) as gen:
            try:
                response = await self._client.messages.create(
                    model=model,
                    max_tokens=max_tokens,
                    system=system,
                    messages=messages,
                    output_config={
                        "format": {"type": "json_schema", "schema": _strict_schema(output_model)}
                    },
                )
            except anthropic.APITimeoutError as exc:
                gen.update(level="ERROR", metadata={"failure": "timeout"})
                meter("timeout")
                return LLMFailure("timeout", str(exc))
            except anthropic.APIError as exc:
                gen.update(level="ERROR", metadata={"failure": type(exc).__name__})
                logger.warning("model call %s failed: %s", name, type(exc).__name__)
                meter("api_error")
                return LLMFailure("api_error", type(exc).__name__)

            usage = getattr(response, "usage", None)
            if usage is not None:
                usage_counts[:] = [usage.input_tokens, usage.output_tokens]
                tracing.record_usage(
                    gen, input_tokens=usage.input_tokens, output_tokens=usage.output_tokens
                )
            if response.stop_reason == "refusal":
                gen.update(level="WARNING", metadata={"stop_reason": "refusal"})
                meter("refusal")
                return LLMFailure("refusal", "model declined the request")
            text = "".join(b.text for b in response.content if getattr(b, "type", "") == "text")
            try:
                parsed = output_model.model_validate(json.loads(text))
            except (json.JSONDecodeError, ValidationError) as exc:
                gen.update(level="ERROR", metadata={"failure": "invalid_output"})
                meter("invalid_output")
                return LLMFailure("invalid_output", str(exc)[:300])
            gen.update(
                output=parsed.model_dump(mode="json"), metadata={"stop": response.stop_reason}
            )
            meter("ok")
            return parsed
