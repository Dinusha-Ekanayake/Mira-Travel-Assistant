"use client";

import { FilePlus, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

import { StaffApiError, type Finding, type StaffMe } from "../api";
import {
  NEW_PAGE_TEMPLATE,
  studioApi,
  type DocumentDetail,
  type DocumentSummary,
  type Revision,
  type RevisionDetail,
} from "../studioApi";
import { DocumentView } from "./DocumentView";
import { Findings } from "./Findings";
import { RevisionView } from "./RevisionView";

type View =
  | { kind: "none" }
  | { kind: "new" }
  | { kind: "document"; docId: string }
  | { kind: "revision"; revisionId: string };

type Props = { me: StaffMe; onSignedOut: () => void };

export function ContentStudio({ me, onSignedOut }: Props) {
  const [documents, setDocuments] = useState<DocumentSummary[]>([]);
  const [queue, setQueue] = useState<Revision[]>([]);
  const [view, setView] = useState<View>({ kind: "none" });
  const [document, setDocument] = useState<DocumentDetail | null>(null);
  const [revision, setRevision] = useState<RevisionDetail | null>(null);
  const [error, setError] = useState("");
  const [findings, setFindings] = useState<Finding[]>([]);
  const [isBusy, setIsBusy] = useState(false);
  // The view on screen, kept in a ref so a load can tell whether its answer still
  // applies, and a ticket per load so only the latest answer for that view is used.
  // Without both, a slow answer for page A could land after page B is opened and the
  // approve or rollback buttons would then act on A.
  const viewRef = useRef<View>(view);
  const loadTicket = useRef(0);

  const fail = useCallback((err: unknown) => {
    if (err instanceof StaffApiError && err.status === 401) return onSignedOut();
    setError(err instanceof StaffApiError ? err.message : "Something went wrong.");
    setFindings(err instanceof StaffApiError ? err.findings : []);
  }, [onSignedOut]);

  const load = useCallback(async () => {
    const ticket = ++loadTicket.current;
    const current = () => ticket === loadTicket.current && viewRef.current === view;
    try {
      const [docs, revisions, doc, rev] = await Promise.all([
        studioApi.documents(),
        studioApi.revisions(),
        view.kind === "document" ? studioApi.document(view.docId) : null,
        view.kind === "revision" ? studioApi.revision(view.revisionId) : null,
      ]);
      if (!current()) return;
      setDocuments(docs);
      setQueue(revisions.filter((r) => r.status === "in_review" || (r.status === "draft" && r.created_by === me.username)));
      if (doc) setDocument(doc);
      if (rev) setRevision(rev);
    } catch (err) {
      if (current()) fail(err);
    }
  }, [view, me.username, fail]);

  useEffect(() => {
    // Synchronises with the studio API whenever the selection changes.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load();
  }, [load]);

  const run = useCallback(async (action: () => Promise<unknown>) => {
    setIsBusy(true);
    setError("");
    setFindings([]);
    try {
      await action();
      await load();
      return true;
    } catch (err) {
      fail(err);
      return false;
    } finally {
      setIsBusy(false);
    }
  }, [load, fail]);

  function open(next: View) {
    viewRef.current = next;
    loadTicket.current++; // anything still loading belongs to the previous view
    setError("");
    setFindings([]);
    setDocument(null);
    setRevision(null);
    setView(next);
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-3">
        <button type="button" className="mira-link inline-flex items-center gap-1" onClick={() => open({ kind: "new" })}>
          <FilePlus size={14} aria-hidden="true" /> New page
        </button>
        <button type="button" className="mira-link inline-flex items-center gap-1" onClick={() => void load()}>
          <RefreshCw size={14} aria-hidden="true" /> Refresh
        </button>
      </div>
      {error ? (
        <div role="alert" className="flex flex-col gap-1">
          <p className="mira-error">{error}</p>
          {findings.length ? <Findings findings={findings} /> : null}
        </div>
      ) : null}
      <div className="grid gap-6 md:grid-cols-[minmax(16rem,22rem)_1fr]">
        <nav aria-label="Content" className="flex flex-col gap-4">
          <section aria-labelledby="queue-title">
            <h2 id="queue-title" className="mb-1 text-sm font-bold">Awaiting approval and your drafts</h2>
            {queue.length === 0 ? <p className="text-sm text-muted">Nothing waiting.</p> : null}
            <ul className="flex flex-col gap-1">
              {queue.map((r) => (
                <li key={r.revision_id}>
                  <button type="button" onClick={() => open({ kind: "revision", revisionId: r.revision_id })}
                    className="w-full rounded border border-line p-2 text-left text-sm">
                    {r.doc_id} v{r.version} · {r.status === "in_review" ? "awaiting approval" : "draft"} · {r.created_by}
                  </button>
                </li>
              ))}
            </ul>
          </section>
          <section aria-labelledby="pages-title">
            <h2 id="pages-title" className="mb-1 text-sm font-bold">Pages</h2>
            <ul className="flex flex-col gap-1">
              {documents.map((d) => (
                <li key={d.doc_id}>
                  <button type="button" onClick={() => open({ kind: "document", docId: d.doc_id })}
                    aria-current={view.kind === "document" && view.docId === d.doc_id ? "true" : undefined}
                    className="flex w-full items-center gap-2 rounded border border-line p-2 text-left text-sm aria-[current=true]:border-brand">
                    <span className="font-semibold">{d.doc_id}</span>
                    <span className="truncate">{d.title}</span>
                    <span className="ml-auto shrink-0 text-muted">
                      {d.is_public ? (d.live_version ? `v${d.live_version}` : "live") : "hidden"}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          </section>
        </nav>
        <section aria-label="Studio detail" className="min-w-0">
          {view.kind === "none" ? <p className="text-sm text-muted">Choose a page, or start a new one.</p> : null}
          {view.kind === "new" ? <NewPage run={run} isBusy={isBusy} onCreated={(id) => open({ kind: "revision", revisionId: id })} /> : null}
          {view.kind === "document" && document?.doc_id === view.docId ? (
            <DocumentView key={document.doc_id + document.history.length} document={document} me={me} run={run}
              isBusy={isBusy} onOpenRevision={(id) => open({ kind: "revision", revisionId: id })} />
          ) : null}
          {view.kind === "revision" && revision?.revision_id === view.revisionId ? (
            <RevisionView key={revision.revision_id + revision.status + revision.markdown.length}
              revision={revision} me={me} run={run} isBusy={isBusy} />
          ) : null}
        </section>
      </div>
    </div>
  );
}

type NewPageProps = {
  run: (action: () => Promise<unknown>) => Promise<boolean>;
  isBusy: boolean;
  onCreated: (revisionId: string) => void;
};

function NewPage({ run, isBusy, onCreated }: NewPageProps) {
  const [markdown, setMarkdown] = useState(NEW_PAGE_TEMPLATE);
  async function create() {
    let id = "";
    const ok = await run(async () => {
      id = (await studioApi.create(markdown, null)).revision_id;
    });
    if (ok && id) onCreated(id);
  }
  return (
    <section className="flex flex-col gap-2" aria-labelledby="new-title">
      <h2 id="new-title" className="text-lg font-bold">New page</h2>
      <label htmlFor="new-markdown" className="text-sm">Page source (front matter, then Markdown)</label>
      <textarea id="new-markdown" className="mira-input min-h-80 py-2 font-mono text-xs" maxLength={50000}
        value={markdown} onChange={(e) => setMarkdown(e.target.value)} />
      <button type="button" className="mira-primary self-start" disabled={isBusy} onClick={() => void create()}>
        Save draft
      </button>
    </section>
  );
}
