import { BookOpenText, UserRound } from "lucide-react";

type HandoffProps = {
  title: string;
  body: string;
  reference?: string;
  actionLabel?: string;
  onAction?: () => void;
};

export function HandoffNotice({ title, body, reference, actionLabel, onAction }: HandoffProps) {
  return (
    <aside className="mira-status" data-tone="info" role="status">
      <UserRound size={18} aria-hidden="true" />
      <div>
        <p className="mira-status-title">{title}</p>
        <p className="mira-status-body">{body}</p>
        {reference ? <p className="mira-fine">Reference: {reference}</p> : null}
        {actionLabel && onAction ? (
          <button type="button" className="mira-secondary" onClick={onAction}>{actionLabel}</button>
        ) : null}
      </div>
    </aside>
  );
}

type Source = { sourceId: string; title: string; section: string };

export function SourceCitation({ sources }: { sources: Source[] }) {
  return (
    <aside className="mira-sources" aria-label="Sources">
      <BookOpenText size={14} aria-hidden="true" />
      <ul>
        {sources.map((s) => (
          <li key={s.sourceId}>
            <span className="mira-source-title">{s.title}</span>
            <span className="mira-source-section"> · {s.section}</span>
          </li>
        ))}
      </ul>
    </aside>
  );
}
