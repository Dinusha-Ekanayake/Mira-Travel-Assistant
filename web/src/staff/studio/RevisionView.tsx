"use client";

import { useState } from "react";

import { formatSriLankaTime } from "../format";
import type { StaffMe } from "../api";
import type { RevisionDetail } from "../studioApi";
import { studioApi } from "../studioApi";
import { Findings } from "./Findings";

type Props = {
  revision: RevisionDetail;
  me: StaffMe;
  run: (action: () => Promise<unknown>) => Promise<boolean>;
  isBusy: boolean;
};

const STATUS_LABEL: Record<RevisionDetail["status"], string> = {
  draft: "Draft",
  in_review: "Awaiting approval",
  published: "Live",
  superseded: "Replaced",
  rejected: "Sent back",
};

export function RevisionView({ revision, me, run, isBusy }: Props) {
  const [markdown, setMarkdown] = useState(revision.markdown);
  const [note, setNote] = useState("");
  const isAuthor = revision.created_by === me.username;
  const canEdit = isAuthor && revision.status === "draft";
  const canReview = me.role === "approver" && revision.status === "in_review" && !isAuthor;
  const dirty = markdown !== revision.markdown;
  const id = revision.revision_id;

  return (
    <article className="flex flex-col gap-4" aria-labelledby="revision-title">
      <header className="flex flex-wrap items-baseline gap-3">
        <h2 id="revision-title" className="text-lg font-bold">
          {revision.doc_id} · v{revision.version}
        </h2>
        <span className="rounded-full border border-line px-2 py-0.5 text-sm">{STATUS_LABEL[revision.status]}</span>
        <span className="text-sm text-muted">
          by {revision.created_by}, {formatSriLankaTime(revision.created_at)}
        </span>
      </header>
      {revision.reviewed_by ? (
        <p className="text-sm">
          Reviewed by {revision.reviewed_by}
          {revision.review_note ? `: “${revision.review_note}”` : ""}
        </p>
      ) : null}

      <section aria-labelledby="checks-title" className="flex flex-col gap-2">
        <h3 id="checks-title" className="font-bold">Checks</h3>
        <Findings findings={revision.findings} />
      </section>

      {canEdit ? (
        <section className="flex flex-col gap-2">
          <label htmlFor="markdown" className="font-bold">Page source</label>
          <textarea id="markdown" className="mira-input min-h-80 py-2 font-mono text-xs" spellCheck
            maxLength={50000} value={markdown} onChange={(e) => setMarkdown(e.target.value)} />
          <div className="flex flex-wrap gap-2">
            <button type="button" className="mira-primary" disabled={isBusy || !dirty}
              onClick={() => void run(() => studioApi.update(id, markdown))}>Save and re-check</button>
            <button type="button" className="mira-primary" disabled={isBusy || dirty || revision.blocked}
              onClick={() => void run(() => studioApi.submit(id))}>Send for approval</button>
          </div>
          {revision.blocked ? <p className="text-sm text-muted">Fix the blocking findings before sending for approval.</p> : null}
        </section>
      ) : null}

      {canReview ? (
        <section aria-labelledby="review-title" className="flex flex-col gap-2 rounded border border-line p-3">
          <h3 id="review-title" className="font-bold">Your review</h3>
          <label htmlFor="review-note" className="text-sm">Note (required to send back)</label>
          <textarea id="review-note" className="mira-input min-h-16 py-2" maxLength={1000} value={note}
            onChange={(e) => setNote(e.target.value)} />
          <div className="flex flex-wrap gap-2">
            <button type="button" className="mira-primary" disabled={isBusy}
              onClick={() => void run(() => studioApi.approve(id, note))}>Approve and publish</button>
            <button type="button" className="mira-link" disabled={isBusy || !note.trim()}
              onClick={() => void run(() => studioApi.reject(id, note.trim()))}>Send back</button>
          </div>
        </section>
      ) : null}
      {me.role === "approver" && isAuthor && revision.status === "in_review" ? (
        <p className="text-sm text-muted">Another approver must review your own revision.</p>
      ) : null}

      <section aria-labelledby="diff-title" className="flex flex-col gap-2">
        <h3 id="diff-title" className="font-bold">Changes from the live page</h3>
        {revision.diff.length ? (
          <pre className="max-h-96 overflow-auto rounded border border-line p-2 text-xs">
            {revision.diff.map((line, i) => (
              <span key={i} className={line.startsWith("+") ? "block text-[var(--cc-leaf)]"
                : line.startsWith("-") ? "block text-[var(--cc-coral)]" : "block"}>{line}</span>
            ))}
          </pre>
        ) : <p className="text-sm text-muted">No changes.</p>}
      </section>

      {revision.preview ? (
        <section aria-labelledby="preview-title" className="flex flex-col gap-2">
          <h3 id="preview-title" className="font-bold">Preview: what Mira will be able to cite</h3>
          {!revision.preview.is_public ? (
            <p className="text-sm">Stays hidden after approval: {revision.preview.exclusion_reason}</p>
          ) : null}
          <div className="flex flex-col gap-3 rounded border border-line p-3">
            <p className="text-base font-bold">{revision.preview.title}</p>
            {revision.preview.sections.map((s) => (
              <div key={s.section_id}>
                <p className="font-semibold">{s.heading} <span className="font-mono text-xs text-muted">{s.section_id}</span></p>
                <p className="whitespace-pre-wrap text-sm">{s.text}</p>
              </div>
            ))}
          </div>
        </section>
      ) : null}
    </article>
  );
}
