"""PgStudioRepo against a real PostgreSQL (the Compose app-db).

Runs only when MIRA_TEST_DATABASE_URL is set, e.g.
postgresql://mira:<password>@127.0.0.1:5433/mira
"""

from __future__ import annotations

import asyncio
import os
import secrets
from datetime import UTC, datetime
from typing import Any

import pytest

from app.api.main import pool_connection_kwargs
from app.booking.pg_store import apply_schema
from app.studio.models import AuditEvent, CheckReport, Revision, RevisionStatus
from app.studio.repo import LiveRevisionChangedError, StaleRevisionError

# Pending in app/db/schema.sql (owned by the API area); applied here until it lands there.
# The statement is idempotent, so it is harmless once schema.sql carries it too.
BASE_REVISION_DDL = "ALTER TABLE content_revisions ADD COLUMN IF NOT EXISTS base_revision_id TEXT"

DB_URL = os.environ.get("MIRA_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DB_URL, reason="MIRA_TEST_DATABASE_URL not set")


def _rev(doc_id: str, version: int, status: RevisionStatus) -> Revision:
    return Revision(
        revision_id="R-" + secrets.token_hex(5).upper(),
        doc_id=doc_id,
        version=version,
        status=status,
        markdown=f"v{version}",
        checks=CheckReport(),
        created_by="agent",
        created_at=datetime.now(UTC),
    )


async def _scenario() -> None:
    from psycopg_pool import AsyncConnectionPool

    from app.studio.pg_repo import PgStudioRepo

    pool: AsyncConnectionPool[Any] = AsyncConnectionPool(
        conninfo=DB_URL or "", open=False, kwargs=pool_connection_kwargs()
    )
    await pool.open(wait=True)
    try:
        await apply_schema(pool)
        async with pool.connection() as conn:
            await conn.execute(BASE_REVISION_DDL)
        repo = PgStudioRepo(pool)
        doc = "T" + str(100 + secrets.randbelow(899))
        first = await repo.insert(_rev(doc, await repo.next_version(doc), RevisionStatus.DRAFT))
        with pytest.raises(StaleRevisionError):
            await repo.insert(first)  # same id and version
        review = first.model_copy(update={"status": RevisionStatus.IN_REVIEW})
        await repo.transition(review, expected=RevisionStatus.DRAFT)
        with pytest.raises(StaleRevisionError):
            await repo.transition(review, expected=RevisionStatus.DRAFT)  # compare-and-set
        live = review.model_copy(update={"status": RevisionStatus.PUBLISHED, "reviewed_by": "b"})
        await repo.make_live(live, expected=RevisionStatus.IN_REVIEW)
        second = _rev(doc, await repo.next_version(doc), RevisionStatus.PUBLISHED)
        await repo.make_live(second, expected=None)
        statuses = {r.revision_id: r.status for r in await repo.history(doc)}
        assert statuses == {
            first.revision_id: RevisionStatus.SUPERSEDED,
            second.revision_id: RevisionStatus.PUBLISHED,
        }
        assert [r.revision_id for r in await repo.live() if r.doc_id == doc] == [second.revision_id]
        removed = await repo.remove_live(doc)
        assert removed is not None
        assert removed.status is RevisionStatus.SUPERSEDED
        await repo.record(
            AuditEvent(actor="b", action="published", subject=doc, created_at=datetime.now(UTC))
        )
        assert [e.action for e in await repo.events(doc)] == ["published"]
    finally:
        await pool.close()


def test_pg_studio_repo_round_trip() -> None:
    asyncio.run(_scenario())


async def _base_scenario() -> None:
    from psycopg_pool import AsyncConnectionPool

    from app.studio.pg_repo import PgStudioRepo

    pool: AsyncConnectionPool[Any] = AsyncConnectionPool(
        conninfo=DB_URL or "", open=False, kwargs=pool_connection_kwargs()
    )
    await pool.open(wait=True)
    try:
        await apply_schema(pool)
        async with pool.connection() as conn:
            await conn.execute(BASE_REVISION_DDL)
        repo = PgStudioRepo(pool)
        doc = "T" + str(100 + secrets.randbelow(899))
        # Two authors draft the same new page: both are based on "nothing live".
        first = await repo.insert(_rev(doc, 1, RevisionStatus.IN_REVIEW))
        second = await repo.insert(_rev(doc, 2, RevisionStatus.IN_REVIEW))
        assert (await repo.get(second.revision_id)) == second  # base None round-trips
        published = first.model_copy(update={"status": RevisionStatus.PUBLISHED})
        await repo.make_live(published, expected=RevisionStatus.IN_REVIEW, expected_live=None)
        late = second.model_copy(update={"status": RevisionStatus.PUBLISHED})
        with pytest.raises(LiveRevisionChangedError):
            await repo.make_live(late, expected=RevisionStatus.IN_REVIEW, expected_live=None)
        assert [r.revision_id for r in await repo.live() if r.doc_id == doc] == [first.revision_id]
        # An edit drafted against the live revision stores and checks that base.
        edit = _rev(doc, 3, RevisionStatus.IN_REVIEW).model_copy(
            update={"base_revision_id": first.revision_id}
        )
        await repo.insert(edit)
        stored = await repo.get(edit.revision_id)
        assert stored is not None
        assert stored.base_revision_id == first.revision_id
        await repo.make_live(
            edit.model_copy(update={"status": RevisionStatus.PUBLISHED}),
            expected=RevisionStatus.IN_REVIEW,
            expected_live=first.revision_id,
        )
        assert [r.revision_id for r in await repo.live() if r.doc_id == doc] == [edit.revision_id]
    finally:
        await pool.close()


def test_pg_publish_refuses_when_the_live_revision_changed() -> None:
    asyncio.run(_base_scenario())
