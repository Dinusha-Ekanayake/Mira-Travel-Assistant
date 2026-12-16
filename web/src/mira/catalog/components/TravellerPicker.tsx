"use client";

import { Minus, Plus, Users } from "lucide-react";
import { useId, useState } from "react";

type Props = {
  title: string;
  adults: number;
  childAges: number[];
  startDate?: string;
  askDate: boolean;
  submitLabel: string;
  /** Earliest date the traveller may pick (YYYY-MM-DD); defaults to today on this device. */
  minDate?: string;
  onSubmit: (values: { adults: number; childAges: string; startDate: string }) => void | Promise<void>;
};

const MAX_TRAVELLERS = 20;
const AGE = /^(?:[0-9]|1[0-7])$/; // whole years, 0 to 17
const SEND_FAILED = "That didn't reach Mira. Check the details and send them again.";

function localToday(): string {
  const now = new Date();
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

export function TravellerPicker({ title, adults, childAges, startDate, askDate, submitLabel, minDate, onSubmit }: Props) {
  const id = useId();
  const [adultCount, setAdultCount] = useState(adults);
  const [ages, setAges] = useState<string[]>(childAges.map(String));
  const [date, setDate] = useState(startDate ?? "");
  const [sent, setSent] = useState(false);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const [earliest] = useState(() => minDate ?? localToday());
  const total = adultCount + ages.length;
  const locked = sent || sending;

  const badAge = ages.some((a) => a !== "" && !AGE.test(a));
  const earlyDate = date !== "" && date < earliest;
  const validAges = ages.every((a) => AGE.test(a));
  const validDate = !askDate || (date !== "" && !earlyDate);
  const canSubmit = !locked && adultCount >= 1 && validAges && validDate;

  async function handleSubmit(event: React.FormEvent) {
    event.preventDefault();
    if (!canSubmit) return;
    setSending(true);
    setError("");
    try {
      await onSubmit({ adults: adultCount, childAges: ages.join(","), startDate: date });
      setSent(true);
    } catch {
      setError(SEND_FAILED); // the form stays editable so the traveller can send again
    } finally {
      setSending(false);
    }
  }

  return (
    <form className="mira-card mira-picker" data-accent="sky" onSubmit={handleSubmit} aria-labelledby={`${id}-title`}>
      <span className="mira-accent-bar" aria-hidden="true" />
      <div className="mira-card-body">
        <h3 id={`${id}-title`} className="mira-title mira-title-row">
          <Users size={18} aria-hidden="true" />
          {title}
        </h3>

        <div className="mira-field-row">
          <span id={`${id}-adults`} className="mira-label">Adults</span>
          <div className="mira-stepper" role="group" aria-labelledby={`${id}-adults`}>
            <button type="button" aria-label="Fewer adults" disabled={locked || adultCount <= 1}
              onClick={() => setAdultCount((n) => n - 1)}><Minus size={16} aria-hidden="true" /></button>
            <output aria-live="polite">{adultCount}</output>
            <button type="button" aria-label="More adults" disabled={locked || total >= MAX_TRAVELLERS}
              onClick={() => setAdultCount((n) => n + 1)}><Plus size={16} aria-hidden="true" /></button>
          </div>
        </div>

        <fieldset className="mira-fieldset" disabled={locked}>
          <legend className="mira-label">Children (ages 0 to 17)</legend>
          {ages.map((age, index) => {
            const inputId = `${id}-age-${index}`;
            return (
              <div key={index} className="mira-inline">
                <label htmlFor={inputId} className="mira-sr-only">Age of child {index + 1}</label>
                <input id={inputId} type="number" inputMode="numeric" min={0} max={17} step={1} value={age} required
                  className="mira-input mira-input-age" aria-invalid={age !== "" && !AGE.test(age)}
                  aria-describedby={badAge ? `${id}-age-err` : undefined}
                  onChange={(e) => setAges((list) => list.map((a, i) => (i === index ? e.target.value : a)))} />
                <button type="button" className="mira-link" aria-label={`Remove child ${index + 1}`}
                  onClick={() => setAges((list) => list.filter((_, i) => i !== index))}>
                  Remove
                </button>
              </div>
            );
          })}
          {badAge ? (
            <p id={`${id}-age-err`} className="mira-error">Enter each child&apos;s age in whole years, from 0 to 17.</p>
          ) : null}
          <button type="button" className="mira-link" disabled={total >= MAX_TRAVELLERS}
            onClick={() => setAges((list) => [...list, ""])}>
            Add a child
          </button>
        </fieldset>

        {askDate ? (
          <div className="mira-field">
            <label htmlFor={`${id}-date`} className="mira-label">Start date</label>
            <input id={`${id}-date`} type="date" className="mira-input" value={date} required disabled={locked}
              min={earliest} aria-invalid={earlyDate} aria-describedby={earlyDate ? `${id}-date-err` : undefined}
              onChange={(e) => setDate(e.target.value)} />
            {earlyDate ? <p id={`${id}-date-err`} className="mira-error">Choose a date from today onwards.</p> : null}
          </div>
        ) : null}

        {error ? <p className="mira-error" role="alert">{error}</p> : null}
        <div className="mira-field-row">
          <button type="submit" className="mira-primary" disabled={!canSubmit}>
            {sending ? "Sending…" : sent ? "Sent" : submitLabel}
          </button>
          {sent ? (
            <button type="button" className="mira-link" onClick={() => setSent(false)}>
              Change details
            </button>
          ) : null}
        </div>
      </div>
    </form>
  );
}
