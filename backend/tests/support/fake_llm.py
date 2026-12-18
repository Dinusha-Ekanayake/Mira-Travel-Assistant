"""A scripted stand-in for LLMClient: graph tests exercise our code, not the model."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, TypeVar

from pydantic import BaseModel

from app.agent.router import Intent, RouterOutput
from app.llm.client import LLMFailure

T = TypeVar("T", bound=BaseModel)


def router_output(intent: Intent = Intent.UNCLEAR, **fields: Any) -> RouterOutput:
    base: dict[str, Any] = {
        "intent": intent,
        "tour_id": None,
        "trip_type": None,
        "traveller_type": None,
        "adults": None,
        "adults_change": None,
        "child_ages": None,
        "children_without_ages": None,
        "date_text": None,
        "destinations": [],
        "duration_days": None,
        "question": None,
        "requested_experience": None,
        "rule_change_request": False,
    }
    return RouterOutput.model_validate({**base, **fields})


Script = Callable[[str], BaseModel | LLMFailure]


@dataclass
class FakeLLM:
    """Maps the traveller text (inside <traveller> tags) to a scripted output per call name."""

    scripts: dict[str, Script] = field(default_factory=dict)
    calls: list[tuple[str, str]] = field(default_factory=list)
    routes: list[tuple[str, str]] = field(default_factory=list)  # (call name, route asked for)
    prompts: list[str] = field(default_factory=list)  # the full user content of each call
    traced: list[dict[str, Any]] = field(default_factory=list)  # what the span would record
    traced_inputs: list[dict[str, Any]] = field(default_factory=list)
    configured: bool = True

    def model_for(self, route: str) -> str:
        return f"fake-{route}"

    async def structured(
        self,
        *,
        name: str,
        route: str,
        system: str,
        messages: list[dict[str, Any]],
        output_model: type[T],
        max_tokens: int = 2_000,
        trace_input: dict[str, Any] | None = None,
        trace_output: Callable[[T], dict[str, Any]] | None = None,
    ) -> T | LLMFailure:
        content = str(messages[-1]["content"])
        text = content.split("<traveller>", 1)[-1].split("</traveller>", 1)[0]
        self.calls.append((name, text))
        self.routes.append((name, route))
        self.prompts.append(content)
        self.traced_inputs.append(dict(trace_input or {}))
        script = self.scripts.get(name)
        if script is None:
            return LLMFailure("not_configured", f"no script for {name}")
        result = script(text)
        if isinstance(result, LLMFailure):
            return result
        parsed = output_model.model_validate(result.model_dump())
        if trace_output is not None:
            self.traced.append(trace_output(parsed))
        return parsed
