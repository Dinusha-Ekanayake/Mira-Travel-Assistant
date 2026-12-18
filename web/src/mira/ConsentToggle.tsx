"use client";

import { useEffect, useId, useRef, useState } from "react";
import { z } from "zod";

// Opt-in for using this browser's tour views in suggestions. Off by default; turning it
// off deletes the history on the server. Suggestions without it use tour links only.
const Consent = z.object({ consent: z.boolean() });

export function ConsentToggle() {
  const id = useId();
  const [consent, setConsent] = useState<boolean | null>(null);
  const [error, setError] = useState("");
  // Changes are saved one at a time, latest choice last: overlapping requests could land
  // out of order and leave the switch showing the opposite of what the server stored.
  // The switch is not disabled while saving, because a disabled control drops keyboard
  // focus; a change made meanwhile is queued instead.
  const [saving, setSaving] = useState(false);
  const saved = useRef<boolean | null>(null); // what the server last confirmed
  const queued = useRef<boolean | null>(null); // the latest choice not yet sent
  const inFlight = useRef(false);

  useEffect(() => {
    const controller = new AbortController();
    fetch("/api/visitor/consent", { credentials: "same-origin", cache: "no-store", signal: controller.signal })
      .then((r) => r.json())
      .then((body: unknown) => {
        const value = Consent.safeParse(body).data?.consent ?? false;
        saved.current = value;
        setConsent(value);
      })
      .catch(() => undefined); // leave the switch hidden if the service is down
    return () => controller.abort();
  }, []);

  async function change(next: boolean) {
    setError("");
    setConsent(next); // show the choice at once; revert below if it was not saved
    queued.current = next;
    if (inFlight.current) return; // the running save picks it up
    inFlight.current = true;
    setSaving(true);
    try {
      while (queued.current !== null) {
        const want = queued.current;
        queued.current = null;
        const response = await fetch("/api/visitor/consent", {
          method: "POST",
          credentials: "same-origin",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ consent: want }),
        });
        const parsed = Consent.safeParse(await response.json());
        if (!response.ok || !parsed.success) throw new Error("bad response");
        saved.current = parsed.data.consent;
      }
      setConsent(saved.current);
    } catch {
      queued.current = null;
      setConsent(saved.current ?? false);
      setError("Couldn't save that. Try again.");
    } finally {
      inFlight.current = false;
      setSaving(false);
    }
  }

  if (consent === null) return null;
  return (
    <div className="ml-auto flex max-w-56 flex-col items-end text-right">
      <label htmlFor={id} className="flex items-center gap-2 text-xs text-muted">
        <input id={id} type="checkbox" className="h-4 w-4 accent-[var(--cc-leaf)]" checked={consent}
          aria-busy={saving} onChange={(e) => void change(e.target.checked)} aria-describedby={`${id}-help`} />
        Personalise suggestions
      </label>
      <p id={`${id}-help`} className="text-[11px] leading-tight text-muted">
        {consent ? "Uses tours you view here. Turn off to delete that history." : "Off: suggestions use tour links only."}
      </p>
      {error ? <p role="alert" className="mira-error text-xs">{error}</p> : null}
    </div>
  );
}
