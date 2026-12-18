"use client";

import { createCatalog } from "@copilotkit/a2ui-renderer";
import { AlertTriangle, CheckCircle2, Info, XCircle } from "lucide-react";

import { BookingForm } from "./components/BookingForm";
import { ItineraryDay } from "./components/ItineraryDay";
import { HandoffNotice, SourceCitation } from "./components/Notices";
import { PriceBreakdown } from "./components/PriceBreakdown";
import { TourCard } from "./components/TourCard";
import { TravellerPicker } from "./components/TravellerPicker";
import { MIRA_CATALOG_ID, checkedBookingForm, checkedPriceBreakdown, miraDefinitions } from "./definitions";

const TONE_ICON = {
  info: Info,
  success: CheckCircle2,
  warning: AlertTriangle,
  error: XCircle,
} as const;

function callable(action: unknown): (() => void) | undefined {
  return typeof action === "function" ? (action as () => void) : undefined;
}

type Dispatch = ((action: unknown) => void) | undefined;

/** Send an action to the agent; rejects when it could not be dispatched. */
async function dispatchEvent(dispatch: Dispatch, name: string, context: Record<string, string | number>) {
  if (!dispatch) throw new Error("actions are not available here");
  // The renderer types dispatch as void, but it returns the dispatch promise.
  await (dispatch({ event: { name, context } }) as unknown);
}

/** Shown in place of a card whose figures do not add up: never show a doubtful price. */
function Unavailable({ what }: { what: string }) {
  return (
    <div className="mira-status" data-tone="warning" role="status">
      <AlertTriangle size={18} aria-hidden="true" />
      <div>
        <p className="mira-status-title">I can&apos;t show this {what}</p>
        <p className="mira-status-body">Something in it doesn&apos;t add up. Please ask me again and I&apos;ll redo it.</p>
      </div>
    </div>
  );
}

export const miraCatalog = createCatalog(
  miraDefinitions,
  {
    TourCard: ({ props }) => (
      <TourCard
        tourId={props.tourId}
        title={props.title}
        duration={props.duration}
        category={props.category}
        summary={props.summary}
        accent={props.accent}
        sourceId={props.sourceId}
        onChoose={callable(props.action)}
      />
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
        onSubmit={(values) => dispatchEvent(dispatch, "submit_party", values)}
      />
    ),
    PriceBreakdown: ({ props }) => {
      if (!checkedPriceBreakdown.safeParse(props).success) return <Unavailable what="quote" />;
      return (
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
      );
    },
    ItineraryDay: ({ props }) => (
      <ItineraryDay
        tourId={props.tourId}
        tourName={props.tourName}
        day={props.day}
        title={props.title}
        summary={props.summary}
        meals={props.meals}
        accommodation={props.accommodation}
        sourceId={props.sourceId}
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
    BookingForm: ({ props, dispatch }) => {
      if (!checkedBookingForm.safeParse(props).success) return <Unavailable what="booking form" />;
      return (
        <BookingForm
          quoteId={props.quoteId}
          tourName={props.tourName}
          payNowUsd={props.payNowUsd}
          paymentTerms={props.paymentTerms}
          onBookQuote={dispatch ? (quoteId) => dispatchEvent(dispatch, "book_quote", { quoteId }) : undefined}
        />
      );
    },
  },
  { catalogId: MIRA_CATALOG_ID, protocolVersion: "v0.9", includeBasicCatalog: false },
);
