"use client";

import { useState } from "react";

import { formatSriLankaTime } from "../format";
import type { StaffMe } from "../api";
import type { DocumentDetail } from "../studioApi";
import { studioApi } from "../studioApi";

type Props = {
  document: DocumentDetail;
  me: StaffMe;
  run: (action: () => Promise<unknown>) => Promise<boolean>;
  isBusy: boolean;
  onOpenRevision: (id: string) => void;
};

export function DocumentView({ document, me, run, isBusy, onOpenRevision }: Props) {
  const [markdown, setMarkdown] = useState(document.markdown);
  const isApprover = me.role === "approver";
  const hasStudioVersion = document.history.some((r) => r.status === "published");

  async function startDraft() {
    let id = "";
    const ok = await run(async () => {
      id = (await studioApi.create(markdown, document.doc_id)).revision_id;
    });
    if (ok && id) onOpenRevision(id);
  }

  return (
    <article className="flex flex-col gap-4" aria-labelledby="doc-title">
      <h2 id="doc-title" className="text-lg font-bold">{document.doc_id}</h2>
      <section className="flex flex-col gap-2">
        <label htmlFor="doc-markdown" className="font-bold">Live page source</label>
        <textarea id="doc-markdown" className="mira-input min-h-80 py-2 font-mono text-xs" maxLength={50000}
          value={markdown} onChange={(e) => setMarkdown(e.target.value)} />
        <button type="button" className="mira-primary self-start" disabled={isBusy || markdown === document.markdown}
          onClick={() => void startDraft()}>Save as a new draft</button>
        <p className="text-sm text-muted">Drafts are checked and stay hidden until an approver publishes them.</p>
      </section>

      <section aria-labelledby="history-title" className="flex flex-col gap-2">
        <h3 id="history-title" className="font-bold">Versions</h3>
        {document.history.length === 0 ? <p className="text-sm text-muted">Only the original file so far.</p> : null}
        <ul className="flex flex-col gap-1 text-sm">
          {document.history.map((r) => (
            <li key={r.revision_id} className="flex flex-wrap items-center gap-2 rounded border border-line p-2">
              <button type="button" className="mira-link" onClick={() => onOpenRevision(r.revision_id)}>
                v{r.version}
              </button>
              <span>{r.status}</span>
              <span className="text-muted">{r.created_by} · {formatSriLankaTime(r.created_at)}</span>
              {r.restored_from ? <span className="text-muted">(rollback)</span> : null}
              {isApprover && r.status === "superseded" ? (
                <button type="button" className="mira-link ml-auto" disabled={isBusy}
                  onClick={() => void run(() => studioApi.rollback(document.doc_id, r.revision_id))}>
                  Roll back to this
                </button>
              ) : null}
            </li>
          ))}
        </ul>
        {isApprover && hasStudioVersion ? (
          <button type="button" className="mira-link self-start" disabled={isBusy}
            onClick={() => void run(() => studioApi.rollback(document.doc_id, null))}>
            {document.has_shipped_file ? "Restore the original file" : "Withdraw this page"}
          </button>
        ) : null}
      </section>

      {document.events.length ? (
        <section aria-labelledby="audit-title" className="flex flex-col gap-1">
          <h3 id="audit-title" className="font-bold">Audit trail</h3>
          <ul className="text-sm text-muted">
            {document.events.map((e, i) => (
              <li key={i}>{formatSriLankaTime(e.created_at)} · {e.actor} · {e.action.replaceAll("_", " ")}</li>
            ))}
          </ul>
        </section>
      ) : null}
    </article>
  );
}
