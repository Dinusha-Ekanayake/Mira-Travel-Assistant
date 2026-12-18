import { BedDouble, Utensils } from "lucide-react";
import { useId } from "react";

import { SourceLine } from "./TourCard";

type Props = {
  tourId: string;
  tourName: string;
  day: number;
  title: string;
  summary?: string;
  meals?: string;
  accommodation?: string;
  sourceId: string;
};

// One day of a published tour, exactly as the published page has it. The backend never
// invents or pads days; this card only lays out what it was given.
export function ItineraryDay({ tourId, tourName, day, title, summary, meals, accommodation, sourceId }: Props) {
  const headingId = useId();
  return (
    <article className="mira-card mira-day" data-accent="teal" data-tour-id={tourId} aria-labelledby={headingId}>
      <span className="mira-accent-bar" aria-hidden="true" />
      <div className="mira-card-body">
        <p className="mira-meta">
          <span>Day {day}</span>
          <span>{tourName}</span>
        </p>
        <h3 id={headingId} className="mira-title">
          <span className="mira-sr-only">Day {day}: </span>
          {title}
        </h3>
        {summary ? <p className="mira-summary">{summary}</p> : null}
        {meals || accommodation ? (
          <dl className="mira-facts">
            {meals ? (
              <div>
                <dt>
                  <Utensils size={14} aria-hidden="true" />
                  Meals
                </dt>
                <dd>{meals}</dd>
              </div>
            ) : null}
            {accommodation ? (
              <div>
                <dt>
                  <BedDouble size={14} aria-hidden="true" />
                  Overnight
                </dt>
                <dd>{accommodation}</dd>
              </div>
            ) : null}
          </dl>
        ) : null}
        <SourceLine sourceId={sourceId} />
      </div>
    </article>
  );
}
