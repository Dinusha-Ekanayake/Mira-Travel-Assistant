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
});
type Result = z.infer<typeof ResultSchema>;

const EMAIL = /^[^@\s]{1,64}@[^@\s]{1,255}\.[A-Za-z]{2,}$/;
const PHONE = /^\+?[0-9 ()-]{6,20}$/;
const NETWORK_ERROR = "I couldn't reach our booking system. Nothing has been charged. Please try again.";

function newKey(): string {
  return crypto.randomUUID();
}

export function BookingForm({ quoteId, tourName, payNowUsd, paymentTerms }: Props) {
  const id = useId();
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [phone, setPhone] = useState("");
  const [method, setMethod] = useState<Method>("test-approve");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<Result | null>(null);
  const [touched, setTouched] = useState(false);
  // One key per payment attempt: a retry after "booking failed" reuses it so the
  // server resumes the paid attempt instead of charging again.
  const keyRef = useRef<string>(newKey());

  const errors = {
    name: name.trim() ? "" : "Enter the lead traveller's name.",
    email: EMAIL.test(email.trim()) ? "" : "Enter a valid email address.",
    phone: !phone.trim() || PHONE.test(phone.trim()) ? "" : "Enter a valid phone number, or leave it blank.",
  };
  const valid = !errors.name && !errors.email && !errors.phone;
  const done = result?.status === "confirmed";
  const final = done || result?.status === "price_changed" || result?.status === "unavailable" || result?.status === "not_found";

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
      const parsed = ResultSchema.safeParse(await response.json().catch(() => null));
      const next: Result = parsed.success
        ? parsed.data
        : { status: "declined", message: NETWORK_ERROR, retry_allowed: true };
      if (next.status === "declined") keyRef.current = newKey(); // a new attempt; nothing was taken
      setResult(next);
    } catch {
      setResult({ status: "declined", message: NETWORK_ERROR, retry_allowed: true });
    } finally {
      setBusy(false);
    }
  }

  if (done) {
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
        {result ? (
          <p className="mira-note" role="alert">{result.message}</p>
        ) : null}
        {!final ? (
          <button type="submit" className="mira-primary" disabled={busy}>
            <Lock size={16} aria-hidden="true" />
            {busy ? "Processing…" : result?.retry_allowed ? "Try again" : `Pay ${formatUsd(payNowUsd)}`}
          </button>
        ) : null}
      </div>
    </form>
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
