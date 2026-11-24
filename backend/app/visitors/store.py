"""Thread ownership and returning-visitor profiles (R2).

- A conversation thread is bound to the owner who first used it; another browser that
  presents the same thread id is refused (RETURN-FOREIGN-SESSION).
- A visitor profile keeps what Mira already knows (trip details, last quote) so a
  returning visitor is not asked again.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool


@dataclass(frozen=True)
class VisitorProfile:
    owner: str
    trip: dict[str, Any]
    last_quote_id: str | None
    consent_browsing: bool = False
    browsing: tuple[str, ...] = ()


class VisitorStore(Protocol):
    async def claim_thread(self, thread_id: str, owner: str) -> bool: ...

    async def load(self, owner: str) -> VisitorProfile | None: ...

    async def save(
        self, owner: str, *, trip: dict[str, Any], last_quote_id: str | None
    ) -> None: ...

    async def set_consent(self, owner: str, consent: bool) -> None: ...

    async def record_view(self, owner: str, tour_id: str) -> None: ...


@dataclass
class InMemoryVisitorStore:
    threads: dict[str, str] = field(default_factory=dict)
    profiles: dict[str, VisitorProfile] = field(default_factory=dict)

    async def claim_thread(self, thread_id: str, owner: str) -> bool:
        return self.threads.setdefault(thread_id, owner) == owner

    async def load(self, owner: str) -> VisitorProfile | None:
        return self.profiles.get(owner)

    async def save(self, owner: str, *, trip: dict[str, Any], last_quote_id: str | None) -> None:
        current = self.profiles.get(owner)
        self.profiles[owner] = VisitorProfile(
            owner,
            dict(trip),
            last_quote_id,  # exactly the conversation's: None forgets a stale quote
            current.consent_browsing if current else False,
            current.browsing if current else (),
        )

    async def set_consent(self, owner: str, consent: bool) -> None:
        current = self.profiles.get(owner) or VisitorProfile(owner, {}, None)
        self.profiles[owner] = VisitorProfile(
            owner,
            current.trip,
            current.last_quote_id,
            consent,
            current.browsing if consent else (),  # withdrawing consent deletes the history
        )

    async def record_view(self, owner: str, tour_id: str) -> None:
        current = self.profiles.get(owner)
        if current is None or not current.consent_browsing:
            return
        views = (*[v for v in current.browsing if v != tour_id], tour_id)[-20:]
        self.profiles[owner] = VisitorProfile(
            owner, current.trip, current.last_quote_id, True, views
        )


class PgVisitorStore:
    def __init__(self, pool: AsyncConnectionPool[Any]) -> None:
        self._pool = pool

    async def claim_thread(self, thread_id: str, owner: str) -> bool:
        async with self._pool.connection() as conn:
            await conn.execute(
                "INSERT INTO thread_owners (thread_id, owner_ref) VALUES (%s, %s) "
                "ON CONFLICT (thread_id) DO NOTHING",
                (thread_id, owner),
            )
            row = await (
                await conn.execute(
                    "SELECT owner_ref FROM thread_owners WHERE thread_id = %s", (thread_id,)
                )
            ).fetchone()
        return bool(row) and row["owner_ref"] == owner

    async def load(self, owner: str) -> VisitorProfile | None:
        async with self._pool.connection() as conn:
            row = await (
                await conn.execute("SELECT * FROM visitors WHERE visitor_ref = %s", (owner,))
            ).fetchone()
        if row is None:
            return None
        return VisitorProfile(
            owner,
            row["trip"],
            row["last_quote_id"],
            row["consent_browsing"],
            tuple(row["browsing"] or ()),
        )

    async def save(self, owner: str, *, trip: dict[str, Any], last_quote_id: str | None) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                """
                INSERT INTO visitors (visitor_ref, trip, last_quote_id) VALUES (%s, %s, %s)
                ON CONFLICT (visitor_ref) DO UPDATE SET
                    trip = EXCLUDED.trip,
                    last_quote_id = EXCLUDED.last_quote_id,
                    updated_at = now()
                """,
                (owner, Jsonb(trip), last_quote_id),
            )

    async def set_consent(self, owner: str, consent: bool) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                """
                INSERT INTO visitors (visitor_ref, consent_browsing) VALUES (%s, %s)
                ON CONFLICT (visitor_ref) DO UPDATE SET
                    consent_browsing = EXCLUDED.consent_browsing,
                    browsing = CASE WHEN EXCLUDED.consent_browsing THEN visitors.browsing
                                    ELSE '[]'::jsonb END,
                    updated_at = now()
                """,
                (owner, consent),
            )

    async def record_view(self, owner: str, tour_id: str) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                """
                UPDATE visitors SET browsing = (
                    SELECT COALESCE(jsonb_agg(v ORDER BY n), '[]'::jsonb) FROM (
                        SELECT v, n FROM (
                            SELECT e.v, e.n
                              FROM jsonb_array_elements_text(browsing) WITH ORDINALITY AS e(v, n)
                             WHERE e.v <> %(t)s
                            UNION ALL SELECT %(t)s, 1000000
                        ) AS all_views ORDER BY n DESC LIMIT 20
                    ) AS views
                ), updated_at = now()
                WHERE visitor_ref = %(o)s AND consent_browsing
                """,
                {"t": tour_id, "o": owner},
            )
