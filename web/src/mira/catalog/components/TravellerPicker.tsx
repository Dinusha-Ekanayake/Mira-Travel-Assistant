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
  onSubmit: (values: { adults: number; childAges: string; startDate: string }) => void;
};

const MAX_TRAVELLERS = 20;

export function TravellerPicker({ title, adults, childAges, startDate, askDate, submitLabel, onSubmit }: Props) {
  const id = useId();
  const [adultCount, setAdultCount] = useState(adults);
  const [ages, setAges] = useState<string[]>(childAges.map(String));
  const [date, setDate] = useState(startDate ?? "");
  const [sent, setSent] = useState(false);
  const total = adultCount + ages.length;

  const validAges = ages.every((a) => a !== "" && Number(a) >= 0 && Number(a) <= 17);
  const canSubmit = !sent && adultCount >= 1 && validAges && (!askDate || date !== "");

  function handleSubmit(event: React.FormEvent) {
    event.preventDefault();
    if (!canSubmit) return;
    setSent(true);
    onSubmit({ adults: adultCount, childAges: ages.join(","), startDate: date });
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
            <button type="button" aria-label="Fewer adults" disabled={sent || adultCount <= 1}
              onClick={() => setAdultCount((n) => n - 1)}><Minus size={16} aria-hidden="true" /></button>
            <output aria-live="polite">{adultCount}</output>
            <button type="button" aria-label="More adults" disabled={sent || total >= MAX_TRAVELLERS}
              onClick={() => setAdultCount((n) => n + 1)}><Plus size={16} aria-hidden="true" /></button>
          </div>
        </div>

        <fieldset className="mira-fieldset" disabled={sent}>
          <legend className="mira-label">Children (ages 0 to 17)</legend>
          {ages.map((age, index) => (
            <label key={index} className="mira-inline">
              <span className="mira-sr-only">Age of child {index + 1}</span>
              <input type="number" inputMode="numeric" min={0} max={17} value={age} required
                className="mira-input mira-input-age"
                onChange={(e) => setAges((list) => list.map((a, i) => (i === index ? e.target.value : a)))} />
              <button type="button" className="mira-link" onClick={() => setAges((list) => list.filter((_, i) => i !== index))}>
                Remove
              </button>
            </label>
          ))}
          <button type="button" className="mira-link" disabled={total >= MAX_TRAVELLERS}
            onClick={() => setAges((list) => [...list, ""])}>
            Add a child
          </button>
        </fieldset>

        {askDate ? (
          <label className="mira-field">
            <span className="mira-label">Start date</span>
            <input type="date" className="mira-input" value={date} required disabled={sent}
              onChange={(e) => setDate(e.target.value)} />
          </label>
        ) : null}

        <button type="submit" className="mira-primary" disabled={!canSubmit}>
          {sent ? "Sent" : submitLabel}
        </button>
      </div>
    </form>
  );
}
