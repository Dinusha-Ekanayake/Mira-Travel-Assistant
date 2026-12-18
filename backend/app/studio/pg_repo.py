"""PostgreSQL implementation of StudioRepo. All SQL is parameterised.

Status changes are compare-and-set (``WHERE status = expected``); publishing supersedes
the previous live revision and promotes the new one in one transaction, and a partial
unique index guarantees at most one live revision per document.
"""

from __future__ import annotations

from typing import Any

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from app.studio.models import AuditEvent, CheckReport, Revision, RevisionStatus
from app.studio.repo import (
    ANY_LIVE,
    AnyLive,
    ExpectedLive,
    LiveRevisionChangedError,
    StaleRevisionError,
)

_SELECT_ONE = """
    SELECT revision_id, doc_id, version, status, markdown, checks, created_by, created_at,
           reviewed_by, reviewed_at, review_note, restored_from, base_revision_id
      FROM content_revisions WHERE revision_id = %s
"""
_SELECT_DOC = """
    SELECT revision_id, doc_id, version, status, markdown, checks, created_by, created_at,
           reviewed_by, reviewed_at, review_note, restored_from, base_revision_id
      FROM content_revisions WHERE doc_id = %s ORDER BY version DESC
"""
_SELECT_RECENT = """
    SELECT revision_id, doc_id, version, status, markdown, checks, created_by, created_at,
           reviewed_by, reviewed_at, review_note, restored_from, base_revision_id
      FROM content_revisions ORDER BY created_at DESC LIMIT %s
"""
_SELECT_LIVE = """
    SELECT revision_id, doc_id, version, status, markdown, checks, created_by, created_at,
           reviewed_by, reviewed_at, review_note, restored_from, base_revision_id
      FROM content_revisions WHERE status = 'published'
"""


def _row_to_revision(row: dict[str, Any]) -> Revision:
    return Revision(
        revision_id=row["revision_id"],
        doc_id=row["doc_id"],
        version=row["version"],
        status=RevisionStatus(row["status"]),
        markdown=row["markdown"],
        checks=CheckReport.model_validate(row["checks"]),
        created_by=row["created_by"],
        created_at=row["created_at"],
        reviewed_by=row["reviewed_by"],
        reviewed_at=row["reviewed_at"],
        review_note=row["review_note"],
        restored_from=row["restored_from"],
        base_revision_id=row.get("base_revision_id"),
    )


def _params(r: Revision) -> tuple[Any, ...]:
    return (
        r.revision_id,
        r.doc_id,
        r.version,
        r.status.value,
        r.markdown,
        Jsonb(r.checks.model_dump(mode="json")),
        r.created_by,
        r.created_at,
        r.reviewed_by,
        r.reviewed_at,
        r.review_note,
        r.restored_from,
        r.base_revision_id,
    )


_INSERT = """
    INSERT INTO content_revisions (revision_id, doc_id, version, status, markdown, checks,
                                   created_by, created_at, reviewed_by, reviewed_at,
                                   review_note, restored_from, base_revision_id)
    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
"""
_UPDATE = """
    UPDATE content_revisions
       SET status = %s, markdown = %s, checks = %s, reviewed_by = %s, reviewed_at = %s,
           review_note = %s
     WHERE revision_id = %s AND status = %s AND (%s::text IS NULL OR markdown = %s)
"""
_LOCK_LIVE = """
    SELECT revision_id FROM content_revisions
     WHERE doc_id = %s AND status = 'published' FOR UPDATE
"""
_SUPERSEDE = """
    UPDATE content_revisions SET status = 'superseded'
     WHERE doc_id = %s AND status = 'published'
    RETURNING *
"""


class PgStudioRepo:
    def __init__(self, pool: AsyncConnectionPool[Any]) -> None:
        self._pool = pool

    async def insert(self, revision: Revision) -> Revision:
        from psycopg.errors import UniqueViolation

        try:
            async with self._pool.connection() as conn:
                await conn.execute(_INSERT, _params(revision))
        except UniqueViolation as exc:
            raise StaleRevisionError("revision already exists") from exc
        return revision

    async def get(self, revision_id: str) -> Revision | None:
        rows = await self._fetch(_SELECT_ONE, (revision_id,))
        return rows[0] if rows else None

    async def history(self, doc_id: str) -> list[Revision]:
        return await self._fetch(_SELECT_DOC, (doc_id,))

    async def recent(self, limit: int = 100) -> list[Revision]:
        return await self._fetch(_SELECT_RECENT, (limit,))

    async def live(self) -> list[Revision]:
        return await self._fetch(_SELECT_LIVE, ())

    async def next_version(self, doc_id: str) -> int:
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                "SELECT COALESCE(MAX(version), 0) + 1 AS v FROM content_revisions"
                " WHERE doc_id = %s",
                (doc_id,),
            )
            row = await cur.fetchone()
        return int(row["v"]) if row else 1

    async def transition(
        self,
        revision: Revision,
        *,
        expected: RevisionStatus,
        expected_markdown: str | None = None,
    ) -> Revision:
        async with self._pool.connection() as conn:
            await self._update(conn, revision, expected, expected_markdown)
        return revision

    async def make_live(
        self,
        revision: Revision,
        *,
        expected: RevisionStatus | None,
        expected_live: ExpectedLive = ANY_LIVE,
    ) -> Revision:
        from psycopg.errors import UniqueViolation

        try:
            async with self._pool.connection() as conn, conn.transaction():
                if not isinstance(expected_live, AnyLive):
                    # Lock the live row so a concurrent approval waits; if no row is live,
                    # the partial unique index stops a second simultaneous publish.
                    cur = await conn.execute(_LOCK_LIVE, (revision.doc_id,))
                    row = await cur.fetchone()
                    live = row["revision_id"] if row else None
                    if live != expected_live:
                        raise LiveRevisionChangedError(f"{revision.doc_id} live revision is {live}")
                await conn.execute(_SUPERSEDE, (revision.doc_id,))
                if expected is None:
                    await conn.execute(_INSERT, _params(revision))
                else:
                    await self._update(conn, revision, expected)
        except UniqueViolation as exc:
            raise StaleRevisionError("another revision went live at the same time") from exc
        return revision

    async def remove_live(self, doc_id: str) -> Revision | None:
        async with self._pool.connection() as conn:
            cur = await conn.execute(_SUPERSEDE, (doc_id,))
            row = await cur.fetchone()
        return _row_to_revision(row) if row else None

    async def record(self, event: AuditEvent) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                "INSERT INTO audit_events (actor, action, subject, detail, created_at)"
                " VALUES (%s, %s, %s, %s, %s)",
                (event.actor, event.action, event.subject, Jsonb(event.detail), event.created_at),
            )

    async def events(self, subject: str | None = None, limit: int = 200) -> list[AuditEvent]:
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                "SELECT actor, action, subject, detail, created_at FROM audit_events"
                " WHERE (%s::text IS NULL OR subject = %s) ORDER BY created_at DESC LIMIT %s",
                (subject, subject, limit),
            )
            rows = await cur.fetchall()
        return [AuditEvent.model_validate(dict(r)) for r in rows]

    async def _fetch(self, sql: str, params: tuple[Any, ...]) -> list[Revision]:
        async with self._pool.connection() as conn:
            cur = await conn.execute(sql, params)  # constant SQL, parameterised values
            rows = await cur.fetchall()
        return [_row_to_revision(r) for r in rows]

    @staticmethod
    async def _update(
        conn: Any, revision: Revision, expected: RevisionStatus, based_on: str | None = None
    ) -> None:
        cur = await conn.execute(
            _UPDATE,
            (
                revision.status.value,
                revision.markdown,
                Jsonb(revision.checks.model_dump(mode="json")),
                revision.reviewed_by,
                revision.reviewed_at,
                revision.review_note,
                revision.revision_id,
                expected.value,
                based_on,
                based_on,
            ),
        )
        if cur.rowcount != 1:
            raise StaleRevisionError("revision changed; reload it")
