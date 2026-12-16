"use client";

import { CheckCircle2, CreditCard, Lock } from "lucide-react";
import { useId, useRef, useState } from "react";
import { z } from "zod";

import { formatUsd } from "../format";

// Contact details go straight to /api/checkout. They are never sent to the chat,
// the model, conversation state or traces.

type Props = {
  quoteId: string;
  tourName: string;
  payNowUsd: number;
  paymentTerms: "full" | "deposit";
  /** Opens the booking form for an updated quote (after `price_changed`). */
  onBookQuote?: (quoteId: string) => void | Promise<void>;
};

const METHODS = [
  { value: "test-approve", label: "Test card: approved" },
  { value: "test-decline", label: "Test card: declined" },
  { value: "test-booking-fails", label: "Test card: booking system error" },
] as const;
type Method = (typeof METHODS)[number]["value"];

const ResultSchema = z.object({
  status: z.enum(["confirmed", "declined", "booking_failed", "price_changed", "unavailable", "not_found"]),
  message: z.string().max(500),
  retry_allowed: z.boolean().optional(),
  booking_ref: z.string().nullable().optional(),
  new_quote_id: z.string().regex(/^Q-[A-Z0-9]{6,20}$/).nullable().optional(),
});
type Result = z.infer<typeof ResultSchema>;

/** What the traveller sees after a submit: the server's answer, or our own explanation. */
type Outcome =
  | { kind: "server"; result: Result }
  | { kind: "local"; message: string };

const EMAIL = /^[^@\s]{1,64}@[^@\s]{1,255}\.[A-Za-z]{2,}$/;
const PHONE = /^\+?[0-9 ()-]{6,20}$/;

// The server may have taken the payment even when we never saw its answer, so these
// messages never claim that nothing was charged. Retrying is safe because the same
// idempotency key resumes the same attempt.
const UNCONFIRMED = "We couldn't confirm the result. Trying again is safe and won't charge you twice.";
const INVALID = "Some details weren't accepted. Check them and try again.";
const TOO_LARGE = "Those details are too long to send. Shorten them and try again.";

function tooManyAttempts(retryAfter: string | null): string {
  const seconds = Number(retryAfter);
  const wait = Number.isInteger(seconds) && seconds > 0 && seconds <= 3600
    ? `in ${seconds < 120 ? `${seconds} seconds` : `${Math.ceil(seconds / 60)} minutes`}`
    : "in a minute";
  return `Too many attempts. Please wait and try again ${wait}.`;
}

function newKey(): string {
  return crypto.randomUUID();
}

/** Interpret a checkout response. Only a parsed answer from the server is a result. */
async function readOutcome(response: Response): Promise<Outcome> {
  const parsed = ResultSchema.safeParse(await response.json().catch(() => null));
  if (response.ok && parsed.success) return { kind: "server", result: parsed.data };
  if (response.status === 422) return { kind: "local", message: INVALID };
  if (response.status === 429) return { kind: "local", message: tooManyAttempts(response.headers.get("retry-after")) };
  if (response.status === 413) return { kind: "local", message: TOO_LARGE };
  return { kind: "local", message: UNCONFIRMED }; // 5xx, a proxy error or an unreadable answer
}

export function BookingForm({ quoteId, tourName, payNowUsd, paymentTerms, onBookQuote }: Props) {
  const id = useId();
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [phone, setPhone] = useState("");
  const [method, setMethod] = useState<Method>("test-approve");
  const [busy, setBusy] = useState(false);
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const [touched, setTouched] = useState(false);
  const [opening, setOpening] = useState(false);
  // One key per payment attempt. It changes only after the server itself answered
  // "declined" (nothing was taken). Every other retry reuses it, so the server resumes
  // the same attempt instead of charging again.
  const keyRef = useRef<string>(newKey());

  const errors = {
    name: name.trim() ? "" : "Enter the lead traveller's name.",
    email: EMAIL.test(email.trim()) ? "" : "Enter a valid email address.",
    phone: !phone.trim() || PHONE.test(phone.trim()) ? "" : "Enter a valid phone number, or leave it blank.",
  };
  const valid = !errors.name && !errors.email && !errors.phone;
  const result = outcome?.kind === "server" ? outcome.result : null;
  const done = result?.status === "confirmed";
  const final = done || result?.status === "price_changed" || result?.status === "unavailable" || result?.status === "not_found";
  const canRetry = outcome?.kind === "local" || !!result?.retry_allowed;
  const message = outcome?.kind === "server" ? outcome.result.message : outcome?.message;

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setTouched(true);
    if (!valid || busy || final) return;
    setBusy(true);
    try {
      const response = await fetch("/api/checkout", {
        method: "POST",
        headers: { "content-type": "application/json" },
        credentials: "same-origin",
        body: JSON.stringify({
          quote_id: quoteId,
          method,
          idempotency_key: keyRef.current,
          contact: { name: name.trim(), email: email.trim(), phone: phone.trim() || null },
        }),
      });
      const next = await readOutcome(response);
      if (next.kind === "server" && next.result.status === "declined") keyRef.current = newKey();
      setOutcome(next);
    } catch {
      setOutcome({ kind: "local", message: UNCONFIRMED }); // the request may still have arrived
    } finally {
      setBusy(false);
    }
  }

  async function openUpdatedQuote(newQuoteId: string) {
    if (!onBookQuote || opening) return;
    setOpening(true);
    try {
      await onBookQuote(newQuoteId);
    } catch {
      setOpening(false); // let the traveller try the button again
    }
  }

  if (done && result) {
    return (
      <div className="mira-status" data-tone="success" role="status">
        <CheckCircle2 size={18} aria-hidden="true" />
        <div>
          <p className="mira-status-title">Booking confirmed</p>
          <p className="mira-status-body">{result.message}</p>
        </div>
      </div>
    );
  }

  const show = (field: keyof typeof errors) => (touched ? errors[field] : "");
  return (
    <form className="mira-card mira-booking" data-accent="leaf" onSubmit={submit} noValidate aria-labelledby={`${id}-t`}>
      <span className="mira-accent-bar" aria-hidden="true" />
      <div className="mira-card-body">
        <h3 id={`${id}-t`} className="mira-title mira-title-row">
          <CreditCard size={18} aria-hidden="true" />
          Book {tourName}
        </h3>
        <p className="mira-detail">
          {paymentTerms === "full" ? "Pay in full now" : "Deposit due now"}: <strong>{formatUsd(payNowUsd)}</strong>
        </p>
        <fieldset className="mira-fieldset" disabled={busy || final}>
          <Field id={`${id}-name`} label="Lead traveller's name" error={show("name")}>
            <input id={`${id}-name`} className="mira-input" autoComplete="name" maxLength={100}
              value={name} onChange={(e) => setName(e.target.value)} aria-invalid={!!show("name")}
              aria-describedby={show("name") ? `${id}-name-err` : undefined} />
          </Field>
          <Field id={`${id}-email`} label="Email" error={show("email")}>
            <input id={`${id}-email`} className="mira-input" type="email" autoComplete="email" maxLength={254}
              value={email} onChange={(e) => setEmail(e.target.value)} aria-invalid={!!show("email")}
              aria-describedby={show("email") ? `${id}-email-err` : undefined} />
          </Field>
          <Field id={`${id}-phone`} label="Phone (optional)" error={show("phone")}>
            <input id={`${id}-phone`} className="mira-input" type="tel" autoComplete="tel" maxLength={20} placeholder="+94 77 123 4567"
              value={phone} onChange={(e) => setPhone(e.target.value)} aria-invalid={!!show("phone")}
              aria-describedby={show("phone") ? `${id}-phone-err` : undefined} />
          </Field>
          <Field id={`${id}-method`} label="Payment (demo, no real card)" error="">
            <select id={`${id}-method`} className="mira-input" value={method}
              onChange={(e) => setMethod(e.target.value as Method)}>
              {METHODS.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
            </select>
          </Field>
        </fieldset>
        {message ? (
          <p className="mira-note" role="alert">{message}</p>
        ) : null}
        {result?.status === "price_changed" ? (
          <PriceChanged newQuoteId={result.new_quote_id ?? null} opening={opening}
            onOpen={onBookQuote ? (q) => void openUpdatedQuote(q) : undefined} />
        ) : null}
        {!final ? (
          <button type="submit" className="mira-primary" disabled={busy}>
            <Lock size={16} aria-hidden="true" />
            {busy ? "Processing…" : canRetry ? "Try again" : `Pay ${formatUsd(payNowUsd)}`}
          </button>
        ) : null}
      </div>
    </form>
  );
}

function PriceChanged({ newQuoteId, opening, onOpen }: {
  newQuoteId: string | null;
  opening: boolean;
  onOpen?: (quoteId: string) => void;
}) {
  if (newQuoteId && onOpen) {
    return (
      <div className="mira-field">
        <p className="mira-fine">Your updated quote is {newQuoteId}. Check the new amount on the next form before you pay.</p>
        <button type="button" className="mira-secondary" disabled={opening} onClick={() => onOpen(newQuoteId)}>
          {opening ? "Opening…" : "Book the updated quote"}
        </button>
      </div>
    );
  }
  return (
    <p className="mira-fine">
      Ask me for the updated price{newQuoteId ? ` (quote ${newQuoteId})` : ""} and book from there.
    </p>
  );
}

function Field({ id, label, error, children }: { id: string; label: string; error: string; children: React.ReactNode }) {
  return (
    <div className="mira-field">
      <label htmlFor={id} className="mira-label">{label}</label>
      {children}
      {error ? <p id={`${id}-err`} className="mira-error">{error}</p> : null}
    </div>
  );
}
