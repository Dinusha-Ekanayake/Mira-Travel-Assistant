"use client";

import { createCatalog } from "@copilotkit/a2ui-renderer";
import { AlertTriangle, CheckCircle2, FileText, Info, XCircle } from "lucide-react";

import { BookingForm } from "./components/BookingForm";
import { HandoffNotice, SourceCitation } from "./components/Notices";
import { PriceBreakdown } from "./components/PriceBreakdown";
import { TravellerPicker } from "./components/TravellerPicker";
import { MIRA_CATALOG_ID, miraDefinitions } from "./definitions";

const TONE_ICON = {
  info: Info,
  success: CheckCircle2,
  warning: AlertTriangle,
  error: XCircle,
} as const;

function callable(action: unknown): (() => void) | undefined {
  return typeof action === "function" ? (action as () => void) : undefined;
}

export const miraCatalog = createCatalog(
  miraDefinitions,
  {
    TourCard: ({ props }) => (
      <article className="mira-card" data-accent={props.accent} aria-labelledby={`tour-${props.tourId}`}>
        <span className="mira-accent-bar" aria-hidden="true" />
        <div className="mira-card-body">
          <p className="mira-meta">
            {props.category ? <span>{props.category}</span> : null}
            <span>{props.duration}</span>
          </p>
          <h3 id={`tour-${props.tourId}`} className="mira-title">
            {props.title}
          </h3>
          <p className="mira-summary">{props.summary}</p>
          {/* The id stays available for staff and tests; travellers see what it is. */}
          <p className="mira-source" data-source-id={props.sourceId} title={props.sourceId}>
            <FileText size={14} aria-hidden="true" />
            <span>From our published tour page</span>
          </p>
          {callable(props.action) ? (
            <button type="button" className="mira-primary" onClick={callable(props.action)}>
              Choose this tour
            </button>
          ) : null}
        </div>
      </article>
    ),
    StatusMessage: ({ props }) => {
      const Icon = TONE_ICON[props.tone];
      const act = callable(props.action);
      return (
        <div className="mira-status" data-tone={props.tone} role={props.tone === "error" ? "alert" : "status"}>
          <Icon size={18} aria-hidden="true" />
          <div>
            <p className="mira-status-title">{props.title}</p>
            <p className="mira-status-body">{props.body}</p>
            {props.actionLabel && act ? (
              <button type="button" className="mira-secondary" onClick={act}>
                {props.actionLabel}
              </button>
            ) : null}
          </div>
        </div>
      );
    },
    TravellerPicker: ({ props, dispatch }) => (
      <TravellerPicker
        title={props.title}
        adults={props.adults}
        childAges={props.childAges}
        startDate={props.startDate}
        askDate={props.askDate}
        submitLabel={props.submitLabel}
        onSubmit={(values) => dispatch?.({ event: { name: "submit_party", context: values } })}
      />
    ),
    PriceBreakdown: ({ props }) => (
      <PriceBreakdown
        quoteId={props.quoteId}
        tourName={props.tourName}
        startDate={props.startDate}
        endDate={props.endDate}
        travellers={props.travellers}
        priceUsd={props.priceUsd}
        depositUsd={props.depositUsd}
        balanceUsd={props.balanceUsd}
        balanceDueDate={props.balanceDueDate}
        paymentTerms={props.paymentTerms}
        yearInferred={props.yearInferred}
        onBook={callable(props.action)}
      />
    ),
    HandoffNotice: ({ props }) => (
      <HandoffNotice
        title={props.title}
        body={props.body}
        reference={props.reference}
        actionLabel={props.actionLabel}
        onAction={callable(props.action)}
      />
    ),
    SourceCitation: ({ props }) => <SourceCitation sources={props.sources} />,
    BookingForm: ({ props }) => (
      <BookingForm
        quoteId={props.quoteId}
        tourName={props.tourName}
        payNowUsd={props.payNowUsd}
        paymentTerms={props.paymentTerms}
      />
    ),
  },
  { catalogId: MIRA_CATALOG_ID, protocolVersion: "v0.9", includeBasicCatalog: false },
);
