"""Content studio routes (R8). Every route needs a staff session; writes need the CSRF
header; the approver-only rules live in StudioService so no route can skip them."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StringConstraints

from app.api.routes_staff import current_staff, require_csrf
from app.security.staff import StaffUser
from app.studio.checks import MAX_MARKDOWN_CHARS
from app.studio.models import AuditEvent, CheckFinding, Revision
from app.studio.service import BlockedError, StudioError, StudioService

router = APIRouter(prefix="/staff/studio")

DocId = Annotated[str, Path(pattern=r"^[TDP]\d{2,3}$")]
RevisionId = Annotated[str, Path(pattern=r"^R-[0-9A-F]{10}$")]
Markdown = Annotated[str, Field(min_length=1, max_length=MAX_MARKDOWN_CHARS)]
# Stripped before the length check, so a blank review note is refused rather than stored.
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


def _studio(request: Request) -> StudioService:
    studio: StudioService = request.app.state.studio
    return studio


Studio = Annotated[StudioService, Depends(_studio)]
Staff = Annotated[StaffUser, Depends(current_staff)]


class RevisionOut(BaseModel):
    revision_id: str
    doc_id: str
    version: int
    status: str
    created_by: str
    created_at: datetime
    reviewed_by: str | None
    reviewed_at: datetime | None
    review_note: str | None
    restored_from: str | None
    blocked: bool
    findings: list[CheckFinding]


class RevisionDetail(RevisionOut):
    markdown: str
    diff: list[str]
    preview: dict[str, Any] | None


class DocumentOut(BaseModel):
    doc_id: str
    title: str
    type: str
    is_public: bool
    live_version: int | None
    exclusion_reason: str | None


class DocumentDetail(BaseModel):
    doc_id: str
    has_shipped_file: bool
    markdown: str
    history: list[RevisionOut]
    events: list[AuditEvent]


class DraftIn(BaseModel):
    doc_id: str | None = Field(default=None, pattern=r"^[TDP]\d{2,3}$")
    markdown: Markdown


class MarkdownIn(BaseModel):
    markdown: Markdown


class ApproveIn(BaseModel):
    note: Note | None = None


class RejectIn(BaseModel):
    note: Note


class RollbackIn(BaseModel):
    to_revision_id: str | None = Field(default=None, pattern=r"^R-[0-9A-F]{10}$")


def _out(r: Revision) -> RevisionOut:
    return RevisionOut(
        revision_id=r.revision_id,
        doc_id=r.doc_id,
        version=r.version,
        status=r.status.value,
        created_by=r.created_by,
        created_at=r.created_at,
        reviewed_by=r.reviewed_by,
        reviewed_at=r.reviewed_at,
        review_note=r.review_note,
        restored_from=r.restored_from,
        blocked=r.checks.blocked,
        findings=list(r.checks.findings),
    )


async def studio_error_handler(_: Request, exc: Exception) -> JSONResponse:
    """Map workflow errors to HTTP. Blocked revisions also return their findings."""
    assert isinstance(exc, StudioError)
    content: dict[str, Any] = {"detail": exc.message}
    if isinstance(exc, BlockedError):
        content["findings"] = [f.model_dump(mode="json") for f in exc.report.findings]
    return JSONResponse(status_code=exc.status_code, content=content)


@router.get("/documents", response_model=list[DocumentOut])
async def list_documents(_: Staff, studio: Studio) -> list[DocumentOut]:
    return [
        DocumentOut(
            doc_id=d.doc_id,
            title=d.title,
            type=d.type.value,
            is_public=d.is_public,
            live_version=d.live_version,
            exclusion_reason=d.exclusion_reason,
        )
        for d in await studio.documents()
    ]


@router.get("/documents/{doc_id}", response_model=DocumentDetail)
async def get_document(doc_id: DocId, _: Staff, studio: Studio) -> DocumentDetail:
    markdown = await studio.live_markdown(doc_id)
    return DocumentDetail(
        doc_id=doc_id,
        has_shipped_file=studio.has_shipped_file(doc_id),
        markdown=markdown,
        history=[_out(r) for r in await studio.history(doc_id)],
        events=await studio.events(doc_id),
    )


@router.get("/revisions", response_model=list[RevisionOut])
async def list_revisions(_: Staff, studio: Studio) -> list[RevisionOut]:
    return [_out(r) for r in await studio.recent()]


@router.get("/revisions/{revision_id}", response_model=RevisionDetail)
async def get_revision(revision_id: RevisionId, _: Staff, studio: Studio) -> RevisionDetail:
    preview = await studio.preview(revision_id)
    doc = preview.document
    page = (
        {
            "title": doc.title,
            "is_public": doc.is_public,
            "exclusion_reason": doc.exclusion_reason,
            "sections": [
                {"section_id": s.section_id, "heading": s.heading, "text": s.text}
                for s in doc.sections
            ],
        }
        if doc is not None
        else None
    )
    base = _out(preview.revision).model_dump()
    return RevisionDetail(
        **base, markdown=preview.revision.markdown, diff=list(preview.diff), preview=page
    )


@router.post("/revisions", response_model=RevisionOut, status_code=201,
             dependencies=[Depends(require_csrf)])  # fmt: skip
async def create_revision(body: DraftIn, user: Staff, studio: Studio) -> RevisionOut:
    return _out(await studio.create_draft(user, body.markdown, doc_id=body.doc_id))


@router.put("/revisions/{revision_id}", response_model=RevisionOut,
            dependencies=[Depends(require_csrf)])  # fmt: skip
async def update_revision(
    revision_id: RevisionId, body: MarkdownIn, user: Staff, studio: Studio
) -> RevisionOut:
    return _out(await studio.update_draft(user, revision_id, body.markdown))


@router.post("/revisions/{revision_id}/submit", response_model=RevisionOut,
             dependencies=[Depends(require_csrf)])  # fmt: skip
async def submit_revision(revision_id: RevisionId, user: Staff, studio: Studio) -> RevisionOut:
    return _out(await studio.submit(user, revision_id))


@router.post("/revisions/{revision_id}/approve", response_model=RevisionOut,
             dependencies=[Depends(require_csrf)])  # fmt: skip
async def approve_revision(
    revision_id: RevisionId, body: ApproveIn, user: Staff, studio: Studio
) -> RevisionOut:
    return _out(await studio.approve(user, revision_id, body.note))


@router.post("/revisions/{revision_id}/reject", response_model=RevisionOut,
             dependencies=[Depends(require_csrf)])  # fmt: skip
async def reject_revision(
    revision_id: RevisionId, body: RejectIn, user: Staff, studio: Studio
) -> RevisionOut:
    return _out(await studio.reject(user, revision_id, body.note))


@router.post("/documents/{doc_id}/rollback", response_model=RevisionOut | None,
             dependencies=[Depends(require_csrf)])  # fmt: skip
async def rollback_document(
    doc_id: DocId, body: RollbackIn, user: Staff, studio: Studio
) -> RevisionOut | None:
    restored = await studio.rollback(user, doc_id, body.to_revision_id)
    return _out(restored) if restored is not None else None
