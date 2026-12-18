"use client";

import { Flag, LogOut, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useId, useRef, useState } from "react";

import { EnquiryDetail } from "./EnquiryDetail";
import { LoginForm } from "./LoginForm";
import { ContentStudio } from "./studio/ContentStudio";
import {
  STATUSES,
  StaffApiError,
  staffApi,
  type Enquiry,
  type EnquiryDetail as Detail,
  type EnquiryStatus,
  type StaffMe,
} from "./api";

type Session = { state: "checking" } | { state: "signed-out" } | { state: "signed-in"; me: StaffMe };
type Tab = "enquiries" | "studio";
const TABS: readonly { id: Tab; label: string }[] = [
  { id: "enquiries", label: "Enquiries" },
  { id: "studio", label: "Content studio" },
];

export function StaffConsole() {
  const [session, setSession] = useState<Session>({ state: "checking" });
  const [tab, setTab] = useState<Tab>("enquiries");
  const [filter, setFilter] = useState<EnquiryStatus | "">("");
  const [items, setItems] = useState<Enquiry[]>([]);
  const [listLoading, setListLoading] = useState(true);
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<Detail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [error, setError] = useState("");
  // Each fetch takes a ticket; an answer whose ticket is no longer the latest is dropped,
  // so a slow response for one enquiry can never replace the one now on screen.
  const listTicket = useRef(0);
  const detailTicket = useRef(0);
  const baseId = useId();
  const tabRefs = useRef<Record<Tab, HTMLButtonElement | null>>({ enquiries: null, studio: null });

  const handleError = useCallback((err: unknown) => {
    if (err instanceof StaffApiError && err.status === 401) {
      setSession({ state: "signed-out" });
      return;
    }
    setError(err instanceof StaffApiError ? err.message : "Something went wrong.");
  }, []);

  const loadList = useCallback(async () => {
    const ticket = ++listTicket.current;
    setListLoading(true);
    setError("");
    try {
      const list = await staffApi.list(filter || undefined);
      if (ticket === listTicket.current) setItems(list);
    } catch (err) {
      if (ticket === listTicket.current) handleError(err);
    } finally {
      if (ticket === listTicket.current) setListLoading(false);
    }
  }, [filter, handleError]);

  const loadDetail = useCallback(async (id: string) => {
    const ticket = ++detailTicket.current;
    setDetailLoading(true);
    try {
      const next = await staffApi.detail(id);
      if (ticket === detailTicket.current) setDetail(next);
    } catch (err) {
      if (ticket === detailTicket.current) handleError(err);
    } finally {
      if (ticket === detailTicket.current) setDetailLoading(false);
    }
  }, [handleError]);

  useEffect(() => {
    staffApi.me().then(
      (me) => setSession({ state: "signed-in", me }),
      () => setSession({ state: "signed-out" }),
    );
  }, []);

  const signedIn = session.state === "signed-in";
  useEffect(() => {
    // Synchronises the list with the staff API when the session, tab or filter changes.
    // Choosing an enquiry loads only its detail.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (signedIn && tab === "enquiries") void loadList();
  }, [signedIn, tab, loadList]);

  function select(id: string) {
    if (id === selected) return;
    setSelected(id);
    setDetail(null);
    void loadDetail(id);
  }

  function refresh() {
    void loadList();
    if (selected) void loadDetail(selected);
  }

  if (session.state === "checking") return <p role="status" className="py-8 text-sm text-muted">Loading…</p>;
  if (session.state === "signed-out") {
    return <LoginForm onSignedIn={(me) => setSession({ state: "signed-in", me })} />;
  }

  async function signOut() {
    await staffApi.logout().catch(() => undefined);
    listTicket.current++;
    detailTicket.current++;
    setSession({ state: "signed-out" });
    setItems([]);
    setDetail(null);
    setSelected(null);
  }

  const tabId = (t: Tab) => `${baseId}-tab-${t}`;
  const panelId = (t: Tab) => `${baseId}-panel-${t}`;

  function onTabKeyDown(event: React.KeyboardEvent<HTMLButtonElement>) {
    const index = TABS.findIndex((t) => t.id === tab);
    const moves: Record<string, number> = {
      ArrowRight: (index + 1) % TABS.length,
      ArrowLeft: (index - 1 + TABS.length) % TABS.length,
      Home: 0,
      End: TABS.length - 1,
    };
    if (!(event.key in moves)) return;
    event.preventDefault();
    const next = TABS[moves[event.key]].id;
    setTab(next);
    tabRefs.current[next]?.focus();
  }

  const header = (
    <div className="flex flex-wrap items-center gap-4 border-b border-line">
      <div role="tablist" aria-label="Staff tools" className="flex gap-4">
        {TABS.map((t) => (
          <button key={t.id} ref={(el) => { tabRefs.current[t.id] = el; }} type="button" role="tab"
            id={tabId(t.id)} aria-controls={panelId(t.id)} aria-selected={tab === t.id}
            tabIndex={tab === t.id ? 0 : -1} onClick={() => setTab(t.id)} onKeyDown={onTabKeyDown}
            className="-mb-px border-b-2 border-transparent px-1 py-2 text-sm font-semibold aria-selected:border-brand">
            {t.label}
          </button>
        ))}
      </div>
      <span className="ml-auto self-center text-sm text-muted">
        {session.me.username} ({session.me.role})
      </span>
      <button type="button" className="mira-link inline-flex items-center gap-1" onClick={() => void signOut()}>
        <LogOut size={14} aria-hidden="true" /> Sign out
      </button>
    </div>
  );

  if (tab === "studio") {
    return (
      <div className="flex flex-col gap-4 py-4">
        {header}
        <div role="tabpanel" id={panelId("studio")} aria-labelledby={tabId("studio")}>
          <ContentStudio me={session.me} onSignedOut={() => setSession({ state: "signed-out" })} />
        </div>
      </div>
    );
  }

  const shownDetail = detail && detail.enquiry.enquiry_id === selected ? detail : null;
  return (
    <div className="flex flex-col gap-4 py-4">
      {header}
      <div role="tabpanel" id={panelId("enquiries")} aria-labelledby={tabId("enquiries")} className="flex flex-col gap-4">
        <div className="flex flex-wrap items-center gap-3">
          <label className="flex items-center gap-2 text-sm">
            Status
            <select className="mira-input" value={filter} onChange={(e) => setFilter(e.target.value as EnquiryStatus | "")}>
              <option value="">All</option>
              {STATUSES.map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
          </label>
          <button type="button" className="mira-link inline-flex items-center gap-1" onClick={refresh}>
            <RefreshCw size={14} aria-hidden="true" /> Refresh
          </button>
        </div>
        {error ? <p role="alert" className="mira-error">{error}</p> : null}
        <div className="grid gap-6 md:grid-cols-[minmax(16rem,22rem)_1fr]">
          <nav aria-label="Enquiries" aria-busy={listLoading}>
            {listLoading && items.length === 0 ? (
              <p role="status" className="text-sm text-muted">Loading enquiries…</p>
            ) : null}
            {!listLoading && items.length === 0 ? <p className="text-sm text-muted">No enquiries.</p> : null}
            <ul className="flex flex-col gap-1">
              {items.map((e) => (
                <li key={e.enquiry_id}>
                  <button type="button" onClick={() => select(e.enquiry_id)} data-enquiry-id={e.enquiry_id}
                    data-quote-id={e.quote_id ?? undefined}
                    aria-current={selected === e.enquiry_id ? "true" : undefined}
                    className="flex w-full flex-col items-start rounded border border-line p-2 text-left text-sm aria-[current=true]:border-brand">
                    <span className="flex w-full items-center gap-2 font-semibold">
                      {e.enquiry_id}
                      {e.staff_flag ? (
                        <Flag size={14} className="text-[var(--cc-coral)]" role="img" aria-label="Needs attention" />
                      ) : null}
                      <span className="ml-auto font-normal text-muted">{e.status}</span>
                    </span>
                    <span className="text-muted">{e.kind} · {e.reason}</span>
                  </button>
                </li>
              ))}
            </ul>
          </nav>
          <section aria-label="Enquiry detail" aria-busy={detailLoading} className="min-w-0">
            {shownDetail ? (
              <EnquiryDetail key={shownDetail.enquiry.enquiry_id} detail={shownDetail} onChanged={refresh} />
            ) : selected && detailLoading ? (
              <p role="status" className="text-sm text-muted">Loading the enquiry…</p>
            ) : (
              <p className="text-sm text-muted">Choose an enquiry to see its details.</p>
            )}
          </section>
        </div>
      </div>
    </div>
  );
}
