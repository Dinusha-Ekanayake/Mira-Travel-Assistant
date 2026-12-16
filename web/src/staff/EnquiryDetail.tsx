"use client";

import { ExternalLink, Flag } from "lucide-react";
import { useState } from "react";

import { formatMoney, formatSriLankaTime } from "./format";
import { STATUSES, StaffApiError, safeLink, staffApi, type EnquiryDetail as Detail, type EnquiryStatus } from "./api";

// Keyed by enquiry id in StaffConsole, so a half-typed note never carries over to
// another enquiry.
type Props = { detail: Detail; onChanged: () => void };

export function EnquiryDetail({ detail, onChanged }: Props) {
  const { enquiry, quote } = detail;
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [isBusy, setIsBusy] = useState(false);
  const trace = safeLink(quote?.trace_url ?? enquiry.trace_url);

  /** Run a write; true when it succeeded. */
  async function run(action: () => Promise<unknown>): Promise<boolean> {
    setIsBusy(true);
    setError("");
    try {
      await action();
      onChanged();
      return true;
    } catch (err) {
      setError(err instanceof StaffApiError ? err.message : "That didn't work. Try again.");
      return false;
    } finally {
      setIsBusy(false);
    }
  }

  async function handleNote(event: React.FormEvent) {
    event.preventDefault();
    const body = note.trim();
    if (!body || isBusy) return;
    // Keep the text when posting failed, so nothing typed is lost.
    if (await run(() => staffApi.addNote(enquiry.enquiry_id, body))) setNote("");
  }

  return (
    <article className="flex flex-col gap-5" aria-labelledby="enquiry-title">
      <header className="flex flex-wrap items-center gap-3">
        <h2 id="enquiry-title" className="text-lg font-bold">{enquiry.enquiry_id}</h2>
        <span className="rounded-full border border-line px-2 py-0.5 text-sm">{enquiry.kind}</span>
        {enquiry.staff_flag ? (
          <span className="inline-flex items-center gap-1 text-sm font-semibold text-[var(--cc-coral)]">
            <Flag size={14} aria-hidden="true" /> Needs attention
          </span>
        ) : null}
        <label className="ml-auto flex items-center gap-2 text-sm">
          Status
          <select className="mira-input" value={enquiry.status} disabled={isBusy}
            onChange={(e) => void run(() => staffApi.setStatus(enquiry.enquiry_id, e.target.value as EnquiryStatus))}>
            {STATUSES.map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
        </label>
      </header>

      <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 text-sm">
        <dt className="text-muted">Reason</dt><dd>{enquiry.reason}</dd>
        <dt className="text-muted">Created</dt><dd>{formatSriLankaTime(enquiry.created_at)}</dd>
        {Object.entries(enquiry.summary).map(([key, value]) => (
          <SummaryRow key={key} label={key} value={value} />
        ))}
      </dl>

      {quote ? (
        <section aria-labelledby="quote-title" className="flex flex-col gap-2">
          <h3 id="quote-title" className="font-bold">
            Quote {quote.quote_id}: {quote.tour_name} ({quote.tour_id}) from {quote.start_date}
          </h3>
          <p className="text-sm">
            Price <strong>{formatMoney("USD", quote.price_usd)}</strong> · deposit {formatMoney("USD", quote.deposit_usd)} ·
            cost {formatMoney("USD", quote.cost_usd)} ·
            gross profit <strong>{quote.gross_profit_pct}%</strong> · vehicle {quote.vehicle}
          </p>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="text-muted">
                <tr><th className="py-1 pr-3">Line</th><th className="pr-3">Qty</th><th className="pr-3">Unit</th>
                  <th className="pr-3">Amount</th><th>Source</th></tr>
              </thead>
              <tbody>
                {quote.lines.map((line, i) => (
                  <tr key={i} className="border-t border-line">
                    <td className="py-1 pr-3">{line.description}</td>
                    <td className="pr-3">{line.quantity}</td>
                    <td className="pr-3">{formatMoney(line.currency, line.unit_amount)}</td>
                    <td className="pr-3">{formatMoney(line.currency, line.amount)}</td>
                    <td className="text-muted">{line.source}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ) : null}

      {trace ? (
        <a href={trace} target="_blank" rel="noopener noreferrer" className="mira-link inline-flex items-center gap-1">
          Open the conversation trace <ExternalLink size={14} aria-hidden="true" />
        </a>
      ) : null}

      <section aria-labelledby="notes-title" className="flex flex-col gap-2">
        <h3 id="notes-title" className="font-bold">Notes</h3>
        {enquiry.notes.length ? (
          <ul className="flex flex-col gap-2">
            {enquiry.notes.map((n, i) => (
              <li key={i} className="rounded border border-line p-2 text-sm">
                <p className="whitespace-pre-wrap">{n.body}</p>
                <p className="text-muted">{n.author} · {formatSriLankaTime(n.created_at)}</p>
              </li>
            ))}
          </ul>
        ) : <p className="text-sm text-muted">No notes yet.</p>}
        <form onSubmit={handleNote} className="flex flex-col gap-2">
          <label className="mira-sr-only" htmlFor="note">Add a note</label>
          <textarea id="note" className="mira-input min-h-20 py-2" maxLength={2000} value={note}
            onChange={(e) => setNote(e.target.value)} placeholder="Add a note for the team" />
          <button type="submit" className="mira-primary self-start" disabled={isBusy || !note.trim()}>Add note</button>
        </form>
      </section>
      {error ? <p role="alert" className="mira-error">{error}</p> : null}
    </article>
  );
}

function SummaryRow({ label, value }: { label: string; value: unknown }) {
  const text = typeof value === "string" || typeof value === "number" ? String(value) : JSON.stringify(value);
  return (
    <>
      <dt className="text-muted">{label}</dt>
      <dd className="break-words font-mono text-xs">{text}</dd>
    </>
  );
}
