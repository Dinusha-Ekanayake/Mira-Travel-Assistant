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

from app.booking.pg_store import apply_schema
from app.studio.models import AuditEvent, CheckReport, Revision, RevisionStatus
from app.studio.repo import StaleRevisionError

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
    from psycopg.rows import dict_row
    from psycopg_pool import AsyncConnectionPool

    from app.studio.pg_repo import PgStudioRepo

    pool: AsyncConnectionPool[Any] = AsyncConnectionPool(
        conninfo=DB_URL or "", open=False, kwargs={"autocommit": True, "row_factory": dict_row}
    )
    await pool.open(wait=True)
    try:
        await apply_schema(pool)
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
