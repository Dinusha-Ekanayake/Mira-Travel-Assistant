"""Content studio records (R8): versioned revisions, check results and the audit trail."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class RevisionStatus(StrEnum):
    DRAFT = "draft"  # editable by its author
    IN_REVIEW = "in_review"  # checks passed; paused for an approver
    PUBLISHED = "published"  # the live version of its document
    SUPERSEDED = "superseded"  # was live; replaced by a later publish or rollback
    REJECTED = "rejected"  # an approver sent it back


class Severity(StrEnum):
    BLOCK = "block"  # cannot be submitted or published
    WARN = "warn"  # shown to staff; does not stop publication


class CheckFinding(_Frozen):
    code: str
    severity: Severity
    message: str


class CheckReport(_Frozen):
    findings: tuple[CheckFinding, ...] = ()

    @property
    def blocked(self) -> bool:
        return any(f.severity is Severity.BLOCK for f in self.findings)


class Revision(_Frozen):
    revision_id: str
    doc_id: str
    version: int = Field(ge=1)
    status: RevisionStatus
    markdown: str
    checks: CheckReport
    created_by: str
    created_at: datetime
    reviewed_by: str | None = None
    reviewed_at: datetime | None = None
    review_note: str | None = None
    restored_from: str | None = None  # set on a rollback revision
    # The live studio revision this one was written against: None when the shipped file
    # (or nothing, for a new page) was live. Publishing refuses if the live page changed.
    base_revision_id: str | None = None


class AuditEvent(_Frozen):
    actor: str
    action: str
    subject: str
    detail: dict[str, str] = Field(default_factory=dict)
    created_at: datetime
