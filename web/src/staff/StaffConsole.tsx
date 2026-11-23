"use client";

import { Flag, LogOut, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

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

export function StaffConsole() {
  const [session, setSession] = useState<Session>({ state: "checking" });
  const [tab, setTab] = useState<Tab>("enquiries");
  const [filter, setFilter] = useState<EnquiryStatus | "">("");
  const [items, setItems] = useState<Enquiry[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<Detail | null>(null);
  const [error, setError] = useState("");

  const handleError = useCallback((err: unknown) => {
    if (err instanceof StaffApiError && err.status === 401) {
      setSession({ state: "signed-out" });
      return;
    }
    setError(err instanceof StaffApiError ? err.message : "Something went wrong.");
  }, []);

  const load = useCallback(async () => {
    setError("");
    try {
      setItems(await staffApi.list(filter || undefined));
      if (selected) setDetail(await staffApi.detail(selected));
    } catch (err) {
      handleError(err);
    }
  }, [filter, selected, handleError]);

  useEffect(() => {
    staffApi.me().then(
      (me) => setSession({ state: "signed-in", me }),
      () => setSession({ state: "signed-out" }),
    );
  }, []);

  useEffect(() => {
    // Synchronises with the staff API whenever the session, filter or selection changes.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (session.state === "signed-in" && tab === "enquiries") void load();
  }, [session.state, tab, load]);

  if (session.state === "checking") return <p role="status" className="py-8 text-sm text-muted">Loading…</p>;
  if (session.state === "signed-out") {
    return <LoginForm onSignedIn={(me) => setSession({ state: "signed-in", me })} />;
  }

  async function signOut() {
    await staffApi.logout().catch(() => undefined);
    setSession({ state: "signed-out" });
    setItems([]);
    setDetail(null);
    setSelected(null);
  }

  const tabs = (
    <div role="tablist" aria-label="Staff tools" className="flex gap-4 border-b border-line">
      {(["enquiries", "studio"] as const).map((t) => (
        <button key={t} type="button" role="tab" aria-selected={tab === t} onClick={() => setTab(t)}
          className="-mb-px border-b-2 border-transparent px-1 py-2 text-sm font-semibold aria-selected:border-brand">
          {t === "enquiries" ? "Enquiries" : "Content studio"}
        </button>
      ))}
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
        {tabs}
        <ContentStudio me={session.me} onSignedOut={() => setSession({ state: "signed-out" })} />
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-4 py-4">
      {tabs}
      <div className="flex flex-wrap items-center gap-3">
        <label className="flex items-center gap-2 text-sm">
          Status
          <select className="mira-input" value={filter} onChange={(e) => setFilter(e.target.value as EnquiryStatus | "")}>
            <option value="">All</option>
            {STATUSES.map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
        </label>
        <button type="button" className="mira-link inline-flex items-center gap-1" onClick={() => void load()}>
          <RefreshCw size={14} aria-hidden="true" /> Refresh
        </button>
      </div>
      {error ? <p role="alert" className="mira-error">{error}</p> : null}
      <div className="grid gap-6 md:grid-cols-[minmax(16rem,22rem)_1fr]">
        <nav aria-label="Enquiries">
          {items.length === 0 ? <p className="text-sm text-muted">No enquiries.</p> : null}
          <ul className="flex flex-col gap-1">
            {items.map((e) => (
              <li key={e.enquiry_id}>
                <button type="button" onClick={() => setSelected(e.enquiry_id)}
                  aria-current={selected === e.enquiry_id ? "true" : undefined}
                  className="flex w-full flex-col items-start rounded border border-line p-2 text-left text-sm aria-[current=true]:border-brand">
                  <span className="flex w-full items-center gap-2 font-semibold">
                    {e.enquiry_id}
                    {e.staff_flag ? <Flag size={14} className="text-[var(--cc-coral)]" aria-label="Needs attention" /> : null}
                    <span className="ml-auto font-normal text-muted">{e.status}</span>
                  </span>
                  <span className="text-muted">{e.kind} · {e.reason}</span>
                </button>
              </li>
            ))}
          </ul>
        </nav>
        <section aria-label="Enquiry detail" className="min-w-0">
          {detail ? <EnquiryDetail detail={detail} onChanged={() => void load()} />
            : <p className="text-sm text-muted">Choose an enquiry to see its details.</p>}
        </section>
      </div>
    </div>
  );
}
