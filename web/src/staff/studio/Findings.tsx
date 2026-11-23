import { AlertTriangle, Ban, CheckCircle2 } from "lucide-react";

import type { Finding } from "../api";

/** Pre-publication check results. Blocking findings first. */
export function Findings({ findings }: { findings: Finding[] }) {
  if (!findings.length) {
    return (
      <p className="inline-flex items-center gap-1 text-sm text-[var(--cc-leaf)]">
        <CheckCircle2 size={14} aria-hidden="true" /> All checks passed.
      </p>
    );
  }
  const ordered = [...findings].sort((a, b) => (a.severity === b.severity ? 0 : a.severity === "block" ? -1 : 1));
  return (
    <ul className="flex flex-col gap-1 text-sm" aria-label="Check results">
      {ordered.map((f, i) => (
        <li key={`${f.code}-${i}`} className="flex items-start gap-2">
          {f.severity === "block" ? (
            <Ban size={14} className="mt-0.5 shrink-0 text-[var(--cc-coral)]" aria-label="Blocks publishing" />
          ) : (
            <AlertTriangle size={14} className="mt-0.5 shrink-0 text-muted" aria-label="Warning" />
          )}
          <span>
            <span className="font-mono text-xs text-muted">{f.code}</span> {f.message}
          </span>
        </li>
      ))}
    </ul>
  );
}
