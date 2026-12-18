"""Server-side staff sessions, so that signing out really ends a session.

The signed cookie names a random session id. The record (username, role, a fingerprint
of the password in force and an expiry) lives here; every staff request checks it, and
signing out deletes it. A copied cookie therefore stops working at sign-out, and a
changed password ends every session made with the old one.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from psycopg_pool import AsyncConnectionPool


@dataclass(frozen=True)
class StaffSession:
    session_id: str
    username: str
    role: str
    credential_tag: str
    expires_at: datetime


def new_session_id() -> str:
    return secrets.token_urlsafe(24)


class StaffSessionStore(Protocol):
    async def create(
        self, *, username: str, role: str, credential_tag: str, ttl_seconds: int
    ) -> StaffSession: ...

    async def get(self, session_id: str) -> StaffSession | None:
        """The live session, or None when unknown, revoked or expired."""
        ...

    async def revoke(self, session_id: str) -> None: ...


class InMemoryStaffSessionStore:
    def __init__(self, max_sessions: int = 10_000) -> None:
        self._sessions: dict[str, StaffSession] = {}
        self._max = max_sessions

    async def create(
        self, *, username: str, role: str, credential_tag: str, ttl_seconds: int
    ) -> StaffSession:
        now = datetime.now(UTC)
        self._sessions = {k: v for k, v in self._sessions.items() if v.expires_at > now}
        while len(self._sessions) >= self._max:  # bounded: drop the oldest
            self._sessions.pop(next(iter(self._sessions)))
        session = StaffSession(
            new_session_id(), username, role, credential_tag, now + timedelta(seconds=ttl_seconds)
        )
        self._sessions[session.session_id] = session
        return session

    async def get(self, session_id: str) -> StaffSession | None:
        session = self._sessions.get(session_id)
        if session is None or session.expires_at <= datetime.now(UTC):
            return None
        return session

    async def revoke(self, session_id: str) -> None:
        self._sessions.pop(session_id, None)


class PgStaffSessionStore:
    def __init__(self, pool: AsyncConnectionPool[Any]) -> None:
        self._pool = pool

    async def create(
        self, *, username: str, role: str, credential_tag: str, ttl_seconds: int
    ) -> StaffSession:
        session_id = new_session_id()
        async with self._pool.connection() as conn:
            await conn.execute("DELETE FROM staff_sessions WHERE expires_at <= now()")
            row = await (
                await conn.execute(
                    "INSERT INTO staff_sessions (session_id, username, role, credential_tag,"
                    " expires_at) VALUES (%s, %s, %s, %s, now() + make_interval(secs => %s))"
                    " RETURNING expires_at",
                    (session_id, username, role, credential_tag, ttl_seconds),
                )
            ).fetchone()
        assert row is not None
        return StaffSession(session_id, username, role, credential_tag, row["expires_at"])

    async def get(self, session_id: str) -> StaffSession | None:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute(
                    "SELECT * FROM staff_sessions WHERE session_id = %s AND expires_at > now()",
                    (session_id,),
                )
            ).fetchone()
        if row is None:
            return None
        return StaffSession(
            row["session_id"], row["username"], row["role"], row["credential_tag"],
            row["expires_at"],
        )  # fmt: skip

    async def revoke(self, session_id: str) -> None:
        async with self._pool.connection() as conn:
            await conn.execute("DELETE FROM staff_sessions WHERE session_id = %s", (session_id,))
