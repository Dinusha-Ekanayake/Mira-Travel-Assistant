"""In-process rate limiting with bounded memory (no external store, no new dependency).

Each limit is a token bucket: ``capacity`` requests, refilled evenly over ``window``
seconds. A bucket costs a few numbers per key, and a key whose bucket has refilled is
indistinguishable from a new one, so it is pruned. The key map is capped: when it is
full, refilled buckets are swept and then the least recently used keys are evicted.

Limits live in one process. With several API workers each one counts separately, which
is still a hard ceiling per worker; a shared store would be needed for an exact global
count.
"""

from __future__ import annotations

import math
import time
from collections import OrderedDict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

DEFAULT_MAX_KEYS = 20_000


@dataclass
class _Bucket:
    tokens: float
    updated: float


class TokenBucketLimiter:
    """At most ``capacity`` hits per ``window`` seconds per key, refilled continuously."""

    def __init__(self, capacity: int, window: float, *, max_keys: int = DEFAULT_MAX_KEYS):
        if capacity < 1 or window <= 0 or max_keys < 1:
            raise ValueError("capacity and max_keys must be >= 1 and window > 0")
        self.capacity = capacity
        self.window = window
        self.max_keys = max_keys
        self._rate = capacity / window
        self._buckets: OrderedDict[str, _Bucket] = OrderedDict()

    def __len__(self) -> int:
        return len(self._buckets)

    def _level(self, key: str, now: float) -> float:
        bucket = self._buckets.get(key)
        if bucket is None:
            return float(self.capacity)
        return min(self.capacity, bucket.tokens + (now - bucket.updated) * self._rate)

    def retry_after(self, key: str, now: float | None = None) -> float:
        """Seconds until one more hit is allowed for ``key`` (0 when allowed now)."""
        now = time.monotonic() if now is None else now
        level = self._level(key, now)
        return 0.0 if level >= 1 else (1 - level) / self._rate

    def hit(self, key: str, now: float | None = None) -> None:
        """Spend one token for ``key`` (callers check ``retry_after`` first)."""
        now = time.monotonic() if now is None else now
        level = self._level(key, now)
        self._buckets[key] = _Bucket(max(0.0, level - 1), now)
        self._buckets.move_to_end(key)
        if len(self._buckets) > self.max_keys:
            self._prune(now)

    def allow(self, key: str, now: float | None = None) -> bool:
        """Check and spend in one step."""
        now = time.monotonic() if now is None else now
        if self.retry_after(key, now) > 0:
            return False
        self.hit(key, now)
        return True

    def reset(self, key: str) -> None:
        self._buckets.pop(key, None)

    def _prune(self, now: float) -> None:
        full = [k for k in self._buckets if self._level(k, now) >= self.capacity]
        for key in full:
            del self._buckets[key]
        while len(self._buckets) > self.max_keys:
            self._buckets.popitem(last=False)  # least recently used


def check_all(limits: Iterable[tuple[TokenBucketLimiter, str]], now: float | None = None) -> float:
    """Spend one hit on every (limiter, key) only if all allow it.

    Returns 0 when the request may proceed, else the longest wait in seconds. A refused
    request spends nothing, so a client blocked by one limit does not drain the others.
    """
    now = time.monotonic() if now is None else now
    pairs: Sequence[tuple[TokenBucketLimiter, str]] = list(limits)
    wait = max((limiter.retry_after(key, now) for limiter, key in pairs), default=0.0)
    if wait > 0:
        return wait
    for limiter, key in pairs:
        limiter.hit(key, now)
    return 0.0


def retry_after_header(seconds: float) -> str:
    """Whole seconds for the ``Retry-After`` header, never 0 for a refused request."""
    return str(max(1, math.ceil(seconds)))
