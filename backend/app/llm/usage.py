"""Metered model usage (token counts and latency per call), for cost and route reports.

The meter records sizes only, never prompts or outputs. It is process-local and is
read by the evaluation runner; production cost tracking lives in Langfuse.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field


@dataclass(frozen=True)
class UsageRecord:
    call: str
    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: int
    outcome: str  # "ok" or an LLMFailure reason
    fallback_from: str | None = None  # set when this call retried a failed cheaper route


@dataclass
class UsageMeter:
    _records: list[UsageRecord] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def record(self, entry: UsageRecord) -> None:
        with self._lock:
            self._records.append(entry)

    def mark(self) -> int:
        with self._lock:
            return len(self._records)

    def since(self, mark: int) -> list[UsageRecord]:
        with self._lock:
            return list(self._records[mark:])


_METER = UsageMeter()


def get_meter() -> UsageMeter:
    return _METER
