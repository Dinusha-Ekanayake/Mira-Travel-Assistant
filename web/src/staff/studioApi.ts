// Content studio client (R8). Responses are validated with Zod; writes carry the CSRF
// header through `call`. Publishing rules are enforced by the API, never by this page.
import { z } from "zod";

import { call } from "./api";

const Finding = z.object({ code: z.string(), severity: z.enum(["block", "warn"]), message: z.string() });

export const REVISION_STATUSES = ["draft", "in_review", "published", "superseded", "rejected"] as const;

const Revision = z.object({
  revision_id: z.string(),
  doc_id: z.string(),
  version: z.number().int(),
  status: z.enum(REVISION_STATUSES),
  created_by: z.string(),
  created_at: z.string(),
  reviewed_by: z.string().nullable(),
  reviewed_at: z.string().nullable(),
  review_note: z.string().nullable(),
  restored_from: z.string().nullable(),
  blocked: z.boolean(),
  findings: z.array(Finding),
});
export type Revision = z.infer<typeof Revision>;

const PreviewSection = z.object({ section_id: z.string(), heading: z.string(), text: z.string() });
const RevisionDetail = Revision.extend({
  markdown: z.string(),
  diff: z.array(z.string()),
  preview: z
    .object({
      title: z.string(),
      is_public: z.boolean(),
      exclusion_reason: z.string().nullable(),
      sections: z.array(PreviewSection),
    })
    .nullable(),
});
export type RevisionDetail = z.infer<typeof RevisionDetail>;

const DocumentSummary = z.object({
  doc_id: z.string(),
  title: z.string(),
  type: z.string(),
  is_public: z.boolean(),
  live_version: z.number().int().nullable(),
  exclusion_reason: z.string().nullable(),
});
export type DocumentSummary = z.infer<typeof DocumentSummary>;

const AuditEvent = z.object({
  actor: z.string(),
  action: z.string(),
  subject: z.string(),
  detail: z.record(z.string(), z.string()),
  created_at: z.string(),
});

const DocumentDetail = z.object({
  doc_id: z.string(),
  has_shipped_file: z.boolean(),
  markdown: z.string(),
  history: z.array(Revision),
  events: z.array(AuditEvent),
});
export type DocumentDetail = z.infer<typeof DocumentDetail>;

const enc = encodeURIComponent;

export const studioApi = {
  documents: () => call("studio/documents", z.array(DocumentSummary)),
  document: (docId: string) => call(`studio/documents/${enc(docId)}`, DocumentDetail),
  revisions: () => call("studio/revisions", z.array(Revision)),
  revision: (id: string) => call(`studio/revisions/${enc(id)}`, RevisionDetail),
  create: (markdown: string, docId: string | null) =>
    call("studio/revisions", Revision, { markdown, doc_id: docId }),
  update: (id: string, markdown: string) => call(`studio/revisions/${enc(id)}`, Revision, { markdown }, "PUT"),
  submit: (id: string) => call(`studio/revisions/${enc(id)}/submit`, Revision, {}),
  approve: (id: string, note: string) =>
    call(`studio/revisions/${enc(id)}/approve`, Revision, { note: note.trim() || null }),
  reject: (id: string, note: string) => call(`studio/revisions/${enc(id)}/reject`, Revision, { note }),
  rollback: (docId: string, toRevisionId: string | null) =>
    call(`studio/documents/${enc(docId)}/rollback`, Revision.nullable(), { to_revision_id: toRevisionId }),
};

export const NEW_PAGE_TEMPLATE = `---
id: "T17"
type: "tour"
title: "New tour title"
status: "published"
last_updated: "2026-11-23"
category: "Day tour"
duration: "1 day"
start: "Colombo"
destinations: ["colombo"]
---

# New tour title

One or two sentences describing the experience. Do not include prices: Mira quotes only
from the rate workbook.

## Inclusions
- Guide
`;
