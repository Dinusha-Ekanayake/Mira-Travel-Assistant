"""Storage for studio revisions and the audit trail.

Every state change is a compare-and-set on the revision's current status, so two staff
members acting on the same revision cannot both succeed. Publishing swaps the live
revision of a document in one transaction.
"""

from __future__ import annotations

import asyncio
from typing import Protocol

from app.studio.models import AuditEvent, Revision, RevisionStatus


class StaleRevisionError(RuntimeError):
    """The revision changed since it was read; the caller should reload and retry."""


class LiveRevisionChangedError(StaleRevisionError):
    """The document's live revision is not the one the caller expected."""


class AnyLive:
    """Sentinel: ``make_live`` does not check which revision is live now."""

    def __repr__(self) -> str:
        return "ANY_LIVE"


ANY_LIVE = AnyLive()
ExpectedLive = str | None | AnyLive


class StudioRepo(Protocol):
    async def insert(self, revision: Revision) -> Revision: ...

    async def get(self, revision_id: str) -> Revision | None: ...

    async def history(self, doc_id: str) -> list[Revision]: ...

    async def recent(self, limit: int = 100) -> list[Revision]: ...

    async def live(self) -> list[Revision]: ...

    async def next_version(self, doc_id: str) -> int: ...

    async def transition(
        self,
        revision: Revision,
        *,
        expected: RevisionStatus,
        expected_markdown: str | None = None,
    ) -> Revision:
        """Store ``revision`` if the stored one still has status ``expected`` (and, when
        given, still has ``expected_markdown``)."""
        ...

    async def make_live(
        self,
        revision: Revision,
        *,
        expected: RevisionStatus | None,
        expected_live: ExpectedLive = ANY_LIVE,
    ) -> Revision:
        """Store ``revision`` (status PUBLISHED) and supersede the previous live one.

        ``expected`` is the stored status the revision must still have, or None when the
        revision is new (a rollback copy). ``expected_live`` is the revision id that must
        be live now (None: no studio revision is live); the check and the swap happen
        together, so two approvals cannot both publish over the same page."""
        ...

    async def remove_live(self, doc_id: str) -> Revision | None:
        """Supersede the live revision so the shipped file is served again."""
        ...

    async def record(self, event: AuditEvent) -> None: ...

    async def events(self, subject: str | None = None, limit: int = 200) -> list[AuditEvent]: ...


class InMemoryStudioRepo:
    def __init__(self) -> None:
        self._revisions: dict[str, Revision] = {}
        self._events: list[AuditEvent] = []
        self._lock = asyncio.Lock()

    async def insert(self, revision: Revision) -> Revision:
        async with self._lock:
            if revision.revision_id in self._revisions or any(
                r.doc_id == revision.doc_id and r.version == revision.version
                for r in self._revisions.values()
            ):
                raise StaleRevisionError("revision already exists")
            self._revisions[revision.revision_id] = revision
            return revision

    async def get(self, revision_id: str) -> Revision | None:
        return self._revisions.get(revision_id)

    async def history(self, doc_id: str) -> list[Revision]:
        return sorted(
            (r for r in self._revisions.values() if r.doc_id == doc_id),
            key=lambda r: r.version,
            reverse=True,
        )

    async def recent(self, limit: int = 100) -> list[Revision]:
        return sorted(self._revisions.values(), key=lambda r: r.created_at, reverse=True)[:limit]

    async def live(self) -> list[Revision]:
        return [r for r in self._revisions.values() if r.status is RevisionStatus.PUBLISHED]

    async def next_version(self, doc_id: str) -> int:
        return 1 + max(
            (r.version for r in self._revisions.values() if r.doc_id == doc_id), default=0
        )

    async def transition(
        self,
        revision: Revision,
        *,
        expected: RevisionStatus,
        expected_markdown: str | None = None,
    ) -> Revision:
        async with self._lock:
            self._check(revision.revision_id, expected)
            current = self._revisions[revision.revision_id]
            if expected_markdown is not None and current.markdown != expected_markdown:
                raise StaleRevisionError("the draft was edited since it was read; reload it")
            self._revisions[revision.revision_id] = revision
            return revision

    async def make_live(
        self,
        revision: Revision,
        *,
        expected: RevisionStatus | None,
        expected_live: ExpectedLive = ANY_LIVE,
    ) -> Revision:
        async with self._lock:
            if not isinstance(expected_live, AnyLive):
                live = next(
                    (
                        r.revision_id
                        for r in self._revisions.values()
                        if r.doc_id == revision.doc_id and r.status is RevisionStatus.PUBLISHED
                    ),
                    None,
                )
                if live != expected_live:
                    raise LiveRevisionChangedError(f"{revision.doc_id} live revision is {live}")
            if expected is None:
                if revision.revision_id in self._revisions:
                    raise StaleRevisionError("revision already exists")
            else:
                self._check(revision.revision_id, expected)
            self._supersede(revision.doc_id)
            self._revisions[revision.revision_id] = revision
            return revision

    async def remove_live(self, doc_id: str) -> Revision | None:
        async with self._lock:
            return self._supersede(doc_id)

    async def record(self, event: AuditEvent) -> None:
        self._events.append(event)

    async def events(self, subject: str | None = None, limit: int = 200) -> list[AuditEvent]:
        chosen = [e for e in self._events if subject is None or e.subject == subject]
        return list(reversed(chosen))[:limit]

    def _check(self, revision_id: str, expected: RevisionStatus) -> None:
        current = self._revisions.get(revision_id)
        if current is None or current.status is not expected:
            raise StaleRevisionError("revision changed; reload it")

    def _supersede(self, doc_id: str) -> Revision | None:
        for r in list(self._revisions.values()):
            if r.doc_id == doc_id and r.status is RevisionStatus.PUBLISHED:
                old = r.model_copy(update={"status": RevisionStatus.SUPERSEDED})
                self._revisions[r.revision_id] = old
                return old
        return None
