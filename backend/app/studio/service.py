"""Content studio workflow (R8): draft -> checks -> review pause -> publish -> reindex.

Rules enforced here, in code:
- any signed-in staff member can draft and preview; only the author edits a draft,
- a revision with blocking findings cannot be submitted or published,
- only an approver can publish, reject or roll back, and never their own revision,
- publishing re-runs the checks against the live catalogue, swaps the live revision in
  one transaction, then rebuilds the search index in one step,
- rollback publishes a copy of an earlier live revision (or restores the shipped file);
  history is never rewritten,
- approval never adds rates: a newly published tour is searchable, but quoting still
  needs a costing row, so price requests for it go to a specialist.
"""

from __future__ import annotations

import asyncio
import difflib
import logging
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from app.content.catalogue import Catalogue, load_base_documents
from app.content.consistency import duration_conflicts, duration_issues
from app.content.curation import strip_front_matter_fields
from app.content.models import ContentIssue, DocType, Document
from app.content.parser import ContentIssueLog, ContentParseError, parse_text
from app.rates.models import RateBook
from app.security.staff import StaffUser
from app.studio.checks import CheckContext, available_images, check_revision
from app.studio.models import AuditEvent, CheckReport, Revision, RevisionStatus
from app.studio.repo import LiveRevisionChangedError, StaleRevisionError, StudioRepo

logger = logging.getLogger(__name__)

MAX_DIFF_LINES = 400
_LIVE_CHANGED = (
    "The live page changed after this revision was drafted. Reject it and start a new "
    "draft from the live page, so the other change is not lost."
)
REFRESH_SECONDS = 30.0


class StudioError(Exception):
    status_code = 400

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class NotFoundError(StudioError):
    status_code = 404


class ForbiddenError(StudioError):
    status_code = 403


class ConflictError(StudioError):
    status_code = 409


class BlockedError(StudioError):
    status_code = 422

    def __init__(self, message: str, report: CheckReport) -> None:
        super().__init__(message)
        self.report = report


@dataclass(frozen=True)
class DocumentSummary:
    doc_id: str
    title: str
    type: DocType
    is_public: bool
    live_version: int | None  # None: the shipped file is live
    exclusion_reason: str | None


@dataclass(frozen=True)
class Preview:
    revision: Revision
    document: Document | None
    diff: tuple[str, ...]


def _signature(live: list[Revision]) -> frozenset[str]:
    return frozenset(r.revision_id for r in live)


def _now() -> datetime:
    return datetime.now(UTC)


def _new_id() -> str:
    return "R-" + secrets.token_hex(5).upper()


class StudioService:
    def __init__(
        self,
        *,
        catalogue: Catalogue,
        content_root: Path,
        rate_book: RateBook,
        repo: StudioRepo,
    ) -> None:
        self._catalogue = catalogue
        self._rate_book = rate_book
        self._repo = repo
        base_docs, base_issues = load_base_documents(content_root)
        self._base_docs = {d.doc_id: d for d in base_docs}
        self._base_issues = base_issues
        self._base_markdown = {
            d.doc_id: strip_front_matter_fields(
                (content_root / d.source_path).read_text(encoding="utf-8")
            )
            for d in base_docs
        }
        self._publish_lock = asyncio.Lock()
        # The dataset's brand/ folder holds the approved assets (it supplies no photos).
        self._image_assets = available_images([content_root.parent / "brand"])
        self._live_signature: frozenset[str] = frozenset()

    # Reading -------------------------------------------------------------------------

    async def documents(self) -> list[DocumentSummary]:
        live = {r.doc_id: r.version for r in await self._repo.live()}
        return [
            DocumentSummary(
                doc_id=d.doc_id,
                title=d.title,
                type=d.type,
                is_public=d.is_public,
                live_version=live.get(d.doc_id),
                exclusion_reason=d.exclusion_reason,
            )
            for d in sorted(self._catalogue.all_documents(), key=lambda d: d.doc_id)
        ]

    async def live_markdown(self, doc_id: str) -> str:
        live = next((r for r in await self._repo.live() if r.doc_id == doc_id), None)
        if live is not None:
            return live.markdown
        if doc_id in self._base_markdown:
            return self._base_markdown[doc_id]
        raise NotFoundError("No such document.")

    async def revision(self, revision_id: str) -> Revision:
        found = await self._repo.get(revision_id)
        if found is None:
            raise NotFoundError("No such revision.")
        return found

    async def history(self, doc_id: str) -> list[Revision]:
        return await self._repo.history(doc_id)

    async def recent(self) -> list[Revision]:
        return await self._repo.recent()

    async def events(self, subject: str | None = None) -> list[AuditEvent]:
        return await self._repo.events(subject)

    async def preview(self, revision_id: str) -> Preview:
        rev = await self.revision(revision_id)
        report, doc = self._check(rev.markdown, self._editing(rev.doc_id))
        try:
            current = await self.live_markdown(rev.doc_id)
        except NotFoundError:
            current = ""
        diff = difflib.unified_diff(
            current.splitlines(), rev.markdown.splitlines(), "live", f"v{rev.version}", lineterm=""
        )
        lines = tuple(diff)[:MAX_DIFF_LINES]
        return Preview(revision=rev.model_copy(update={"checks": report}), document=doc, diff=lines)

    # Drafting ------------------------------------------------------------------------

    async def create_draft(
        self, actor: StaffUser, markdown: str, *, doc_id: str | None
    ) -> Revision:
        if doc_id is not None and self._catalogue.find_document(doc_id) is None:
            raise NotFoundError("No such document.")
        report, doc = self._check(markdown, doc_id)
        target = doc_id or (doc.doc_id if doc is not None else None)
        if target is None:
            raise BlockedError("The draft cannot be read. Fix the front matter.", report)
        if doc_id is None and self._catalogue.find_document(target) is not None:
            raise BlockedError(f"{target} already exists; edit that page instead.", report)
        rev = Revision(
            revision_id=_new_id(),
            doc_id=target,
            version=await self._repo.next_version(target),
            status=RevisionStatus.DRAFT,
            markdown=markdown,
            checks=report,
            created_by=actor.username,
            created_at=_now(),
            base_revision_id=await self._live_revision_id(target),
        )
        try:
            saved = await self._repo.insert(rev)
        except StaleRevisionError as exc:
            raise ConflictError("Someone saved a revision at the same time. Try again.") from exc
        await self._audit(actor, "draft_created", saved, version=str(saved.version))
        return saved

    async def update_draft(self, actor: StaffUser, revision_id: str, markdown: str) -> Revision:
        rev = await self._own_draft(actor, revision_id)
        report, _ = self._check(markdown, self._editing(rev.doc_id))
        updated = rev.model_copy(update={"markdown": markdown, "checks": report})
        saved = await self._transition(updated, RevisionStatus.DRAFT, rev.markdown)
        await self._audit(actor, "draft_updated", saved)
        return saved

    async def submit(self, actor: StaffUser, revision_id: str) -> Revision:
        rev = await self._own_draft(actor, revision_id)
        report, _ = self._check(rev.markdown, self._editing(rev.doc_id))
        if report.blocked:
            raise BlockedError("Fix the blocking findings before review.", report)
        moved = rev.model_copy(update={"status": RevisionStatus.IN_REVIEW, "checks": report})
        saved = await self._transition(moved, RevisionStatus.DRAFT, rev.markdown)
        await self._audit(actor, "submitted", saved)
        return saved

    # Approval ------------------------------------------------------------------------

    async def approve(self, actor: StaffUser, revision_id: str, note: str | None) -> Revision:
        self._require_approver(actor)
        async with self._publish_lock:
            rev = await self.revision(revision_id)
            if rev.status is not RevisionStatus.IN_REVIEW:
                raise ConflictError("Only a revision awaiting review can be published.")
            if rev.created_by == actor.username:
                raise ForbiddenError("A second person must approve your own revision.")
            await self._require_same_base(rev)
            report, _ = self._check(rev.markdown, self._editing(rev.doc_id))
            if report.blocked:
                raise BlockedError("The revision no longer passes the checks.", report)
            live = rev.model_copy(
                update={
                    "status": RevisionStatus.PUBLISHED,
                    "checks": report,
                    "reviewed_by": actor.username,
                    "reviewed_at": _now(),
                    "review_note": note,
                }
            )
            try:
                saved = await self._repo.make_live(
                    live, expected=RevisionStatus.IN_REVIEW, expected_live=rev.base_revision_id
                )
            except LiveRevisionChangedError as exc:
                raise ConflictError(_LIVE_CHANGED) from exc
            except StaleRevisionError as exc:
                raise ConflictError("The revision changed. Reload it.") from exc
            await self.rebuild()
        await self._audit(actor, "published", saved, version=str(saved.version))
        return saved

    async def reject(self, actor: StaffUser, revision_id: str, note: str) -> Revision:
        self._require_approver(actor)
        rev = await self.revision(revision_id)
        if rev.status is not RevisionStatus.IN_REVIEW:
            raise ConflictError("Only a revision awaiting review can be rejected.")
        rejected = rev.model_copy(
            update={
                "status": RevisionStatus.REJECTED,
                "reviewed_by": actor.username,
                "reviewed_at": _now(),
                "review_note": note,
            }
        )
        saved = await self._transition(rejected, RevisionStatus.IN_REVIEW, rev.markdown)
        await self._audit(actor, "rejected", saved)
        return saved

    async def rollback(
        self, actor: StaffUser, doc_id: str, to_revision_id: str | None
    ) -> Revision | None:
        """Republish an earlier live revision. With None, take the studio version down:
        the shipped file is served again, or a page created in the studio is withdrawn."""
        self._require_approver(actor)
        if self._catalogue.find_document(doc_id) is None:
            raise NotFoundError("No such document.")
        async with self._publish_lock:
            if to_revision_id is None:
                removed = await self._repo.remove_live(doc_id)
                if removed is None:
                    raise ConflictError("This page has no studio version to take down.")
                await self.rebuild()
                action = "restored_shipped_file" if doc_id in self._base_docs else "withdrawn"
                await self._record(actor, action, doc_id, {"revision": removed.revision_id})
                return removed
            target = await self.revision(to_revision_id)
            if target.doc_id != doc_id or target.status is not RevisionStatus.SUPERSEDED:
                raise ConflictError("Roll back only to an earlier published revision of this page.")
            report, _ = self._check(target.markdown, doc_id)
            if report.blocked:
                raise BlockedError("That revision no longer passes the checks.", report)
            copy = Revision(
                revision_id=_new_id(),
                doc_id=doc_id,
                version=await self._repo.next_version(doc_id),
                status=RevisionStatus.PUBLISHED,
                markdown=target.markdown,
                checks=report,
                created_by=actor.username,
                created_at=_now(),
                reviewed_by=actor.username,
                reviewed_at=_now(),
                review_note=f"Rollback to v{target.version}",
                restored_from=target.revision_id,
                base_revision_id=await self._live_revision_id(doc_id),
            )
            try:
                saved = await self._repo.make_live(copy, expected=None)
            except StaleRevisionError as exc:
                raise ConflictError(
                    "Someone changed this page at the same time. Try again."
                ) from exc
            await self.rebuild()
        await self._audit(actor, "rolled_back", saved, restored=target.revision_id)
        return saved

    # Index ---------------------------------------------------------------------------

    async def rebuild(self) -> None:
        """Rebuild the catalogue from the shipped files plus each live revision."""
        live_revisions = await self._repo.live()
        issues = ContentIssueLog()
        overlays: dict[str, Document] = {}
        for rev in live_revisions:
            try:
                overlays[rev.doc_id] = parse_text(
                    rev.markdown,
                    f"studio/{rev.doc_id}@v{rev.version}.md",
                    issues,
                    status_override="published",
                )
            except ContentParseError:
                # Never let one stored revision stop the service: serve the shipped page.
                logger.exception("live revision %s cannot be parsed; skipped", rev.revision_id)
        documents = [d for i, d in self._base_docs.items() if i not in overlays]
        documents += overlays.values()
        kept: list[ContentIssue] = [i for i in self._base_issues if i.doc_id not in overlays]
        conflicts = duration_issues(duration_conflicts(documents, self._rate_book))
        self._catalogue.replace(documents, [*kept, *issues.items, *conflicts])
        self._live_signature = _signature(live_revisions)
        logger.info("catalogue rebuilt: %d studio revisions live", len(overlays))

    async def refresh_if_changed(self) -> bool:
        """Rebuild if another process published, rolled back or withdrew a page."""
        if _signature(await self._repo.live()) == self._live_signature:
            return False
        await self.rebuild()
        return True

    async def watch(self, interval_seconds: float = REFRESH_SECONDS) -> None:
        """Keep this process's catalogue in step with the shared database."""
        while True:
            await asyncio.sleep(interval_seconds)
            try:
                await self.refresh_if_changed()
            except Exception:  # keep watching; the next poll may succeed
                logger.exception("catalogue refresh failed")

    # Helpers -------------------------------------------------------------------------

    def _context(self) -> CheckContext:
        docs = self._catalogue.all_documents()
        return CheckContext(
            existing_ids=frozenset(d.doc_id for d in docs),
            destination_slugs=frozenset(
                Path(d.source_path).stem.split("@")[0]
                for d in docs
                if d.type is DocType.DESTINATION and d.is_public
            ),
            rate_book=self._rate_book,
            existing_types={d.doc_id: d.type for d in docs},
            public_ids=frozenset(d.doc_id for d in docs if d.is_public),
            image_assets=self._image_assets,
            live_text={d.doc_id: "\n".join(s.text for s in d.sections) for d in docs},
        )

    async def _live_revision_id(self, doc_id: str) -> str | None:
        return next((r.revision_id for r in await self._repo.live() if r.doc_id == doc_id), None)

    async def _require_same_base(self, rev: Revision) -> None:
        """Refuse to publish over a page that changed after this revision was drafted.

        Without this, two authors drafting the same new page id, or editing the same page
        in parallel, would each publish over the other and silently lose their work.
        """
        live = await self._live_revision_id(rev.doc_id)
        if live == rev.base_revision_id:
            return
        if rev.base_revision_id is None and rev.doc_id not in self._base_docs:
            raise ConflictError(
                f"{rev.doc_id} was published by someone else while this draft waited. "
                "Reject this revision and start a new draft from the live page."
            )
        raise ConflictError(_LIVE_CHANGED)

    def _check(self, markdown: str, editing: str | None) -> tuple[CheckReport, Document | None]:
        return check_revision(markdown, editing=editing, ctx=self._context())

    def _editing(self, doc_id: str) -> str | None:
        """A page not yet in the catalogue is checked as new until its first publish."""
        return doc_id if self._catalogue.find_document(doc_id) is not None else None

    async def _own_draft(self, actor: StaffUser, revision_id: str) -> Revision:
        rev = await self.revision(revision_id)
        if rev.created_by != actor.username:
            raise ForbiddenError("Only the author can change a draft.")
        if rev.status is not RevisionStatus.DRAFT:
            raise ConflictError("Only a draft can be changed.")
        return rev

    async def _transition(self, rev: Revision, expected: RevisionStatus, based_on: str) -> Revision:
        """Compare-and-set on status and content: a stale read never overwrites an edit."""
        try:
            return await self._repo.transition(rev, expected=expected, expected_markdown=based_on)
        except StaleRevisionError as exc:
            raise ConflictError("The revision changed. Reload it.") from exc

    def has_shipped_file(self, doc_id: str) -> bool:
        return doc_id in self._base_docs

    @staticmethod
    def _require_approver(actor: StaffUser) -> None:
        if not actor.can_publish:
            raise ForbiddenError("Only an approver can do this.")

    async def _audit(self, actor: StaffUser, action: str, rev: Revision, **detail: str) -> None:
        await self._record(actor, action, rev.doc_id, {"revision": rev.revision_id, **detail})

    async def _record(
        self, actor: StaffUser, action: str, subject: str, detail: dict[str, str]
    ) -> None:
        await self._repo.record(
            AuditEvent(
                actor=actor.username,
                action=action,
                subject=subject,
                detail=detail,
                created_at=_now(),
            )
        )
