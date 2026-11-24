"""Idempotency for state-changing MCP calls, scoped by (caller, key).

The key is reserved before the work runs, so two concurrent calls with the same key
cannot both create an enquiry. Reusing a key with different arguments is refused, the
usual idempotency-key contract.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

# A reservation with no result after this long belongs to a call that died; it may be
# taken over by a retry with the same arguments.
STALE_AFTER = timedelta(minutes=10)


class IdempotencyConflictError(RuntimeError):
    """The key was used with different arguments, or its first call is still running."""


@dataclass(frozen=True)
class Reservation:
    is_new: bool
    result: dict[str, Any] | None  # the stored result when the key was already used


class IdempotencyStore(Protocol):
    async def reserve(self, principal: str, key: str, request_hash: str) -> Reservation: ...

    async def complete(self, principal: str, key: str, result: dict[str, Any]) -> None: ...

    async def release(self, principal: str, key: str) -> None:
        """Forget a reservation whose work failed, so the caller can retry."""
        ...


class InMemoryIdempotencyStore:
    def __init__(self) -> None:
        self._rows: dict[tuple[str, str], tuple[str, dict[str, Any] | None, datetime]] = {}
        self._lock = asyncio.Lock()

    async def reserve(self, principal: str, key: str, request_hash: str) -> Reservation:
        now = datetime.now(UTC)
        async with self._lock:
            row = self._rows.get((principal, key))
            stuck = row is not None and row[1] is None and now - row[2] > STALE_AFTER
            if row is None or (stuck and row[0] == request_hash):
                self._rows[(principal, key)] = (request_hash, None, now)
                return Reservation(is_new=True, result=None)
        return _existing(row[0], row[1], request_hash)

    async def complete(self, principal: str, key: str, result: dict[str, Any]) -> None:
        async with self._lock:
            request_hash, _, created = self._rows[(principal, key)]
            self._rows[(principal, key)] = (request_hash, result, created)

    async def release(self, principal: str, key: str) -> None:
        async with self._lock:
            self._rows.pop((principal, key), None)


def _existing(stored_hash: str, result: dict[str, Any] | None, request_hash: str) -> Reservation:
    if stored_hash != request_hash:
        raise IdempotencyConflictError("This idempotency key was used for a different request.")
    if result is None:
        raise IdempotencyConflictError("The first request with this key is still running.")
    return Reservation(is_new=False, result=result)


class PgIdempotencyStore:
    def __init__(self, pool: Any) -> None:
        self._pool = pool

    async def reserve(self, principal: str, key: str, request_hash: str) -> Reservation:
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                "INSERT INTO mcp_requests (principal, idem_key, request_hash) VALUES (%s, %s, %s)"
                " ON CONFLICT (principal, idem_key) DO UPDATE SET created_at = now()"
                " WHERE mcp_requests.result IS NULL"
                " AND mcp_requests.request_hash = EXCLUDED.request_hash"
                " AND mcp_requests.created_at < now() - %s"
                " RETURNING idem_key",
                (principal, key, request_hash, STALE_AFTER),
            )
            if await cur.fetchone() is not None:
                return Reservation(is_new=True, result=None)
            cur = await conn.execute(
                "SELECT request_hash, result FROM mcp_requests"
                " WHERE principal = %s AND idem_key = %s",
                (principal, key),
            )
            row = await cur.fetchone()
        if row is None:  # released between the two statements; treat as a fresh retry
            raise IdempotencyConflictError("The first request with this key is still running.")
        return _existing(row["request_hash"], row["result"], request_hash)

    async def complete(self, principal: str, key: str, result: dict[str, Any]) -> None:
        from psycopg.types.json import Jsonb

        async with self._pool.connection() as conn:
            await conn.execute(
                "UPDATE mcp_requests SET result = %s WHERE principal = %s AND idem_key = %s",
                (Jsonb(result), principal, key),
            )

    async def release(self, principal: str, key: str) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                "DELETE FROM mcp_requests"
                " WHERE principal = %s AND idem_key = %s AND result IS NULL",
                (principal, key),
            )
