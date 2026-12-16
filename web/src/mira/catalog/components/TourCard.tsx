import { FileText } from "lucide-react";
import { useId } from "react";

import type { ACCENTS } from "../definitions";

type Props = {
  tourId: string;
  title: string;
  duration: string;
  category?: string;
  summary: string;
  accent: (typeof ACCENTS)[number];
  sourceId: string;
  onChoose?: () => void;
};

export function TourCard({ tourId, title, duration, category, summary, accent, sourceId, onChoose }: Props) {
  // The same tour can be shown twice in one conversation, so ids come from React.
  const headingId = useId();
  return (
    <article className="mira-card" data-accent={accent} data-tour-id={tourId} aria-labelledby={headingId}>
      <span className="mira-accent-bar" aria-hidden="true" />
      <div className="mira-card-body">
        <p className="mira-meta">
          {category ? <span>{category}</span> : null}
          <span>{duration}</span>
        </p>
        <h3 id={headingId} className="mira-title">
          {title}
        </h3>
        <p className="mira-summary">{summary}</p>
        <SourceLine sourceId={sourceId} />
        {onChoose ? (
          <button type="button" className="mira-primary" onClick={onChoose}>
            Choose this tour
          </button>
        ) : null}
      </div>
    </article>
  );
}

/** Where a card's facts come from. The id stays available for staff and tests; travellers see what it is. */
export function SourceLine({ sourceId }: { sourceId: string }) {
  return (
    <p className="mira-source" data-source-id={sourceId} title={sourceId}>
      <FileText size={14} aria-hidden="true" />
      <span>From our published tour page</span>
    </p>
  );
}
