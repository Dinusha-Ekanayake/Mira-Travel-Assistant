// Mira's component catalogue contract. Mirrors backend/app/ui/catalog.py: every surface
// the backend sends is validated there first, and again here before rendering.
import { ActionSchema } from "@a2ui/web_core/v0_9";
import type { CatalogDefinitions } from "@copilotkit/a2ui-renderer";
import { z } from "zod";

export const MIRA_CATALOG_ID = "https://ceylon-compass.example/a2ui/catalogs/mira/v1";

export const ACCENTS = ["teal", "leaf", "sun", "sky", "coral"] as const;

const isoDate = z.string().regex(/^\d{4}-\d{2}-\d{2}$/);
// Contract 1: tour ids are "T" and two or three digits everywhere.
export const TOUR_ID = /^T\d{2,3}$/;
const tourId = z.string().regex(TOUR_ID);
const quoteId = z.string().regex(/^Q-[A-Z0-9]{6,20}$/);

export const miraDefinitions = {
  TourCard: {
    description: "A published tour from the Ceylon Compass catalogue, with its source.",
    props: z
      .object({
        tourId,
        title: z.string().min(1).max(120),
        duration: z.string().max(40),
        category: z.string().max(40).optional(),
        summary: z.string().max(400),
        accent: z.enum(ACCENTS),
        sourceId: z.string().max(80),
        action: ActionSchema.optional(),
      })
      .strict(),
  },
  StatusMessage: {
    description: "Progress, success or a friendly failure with a way forward.",
    props: z
      .object({
        tone: z.enum(["info", "success", "warning", "error"]),
        title: z.string().max(80),
        body: z.string().max(400),
        actionLabel: z.string().max(40).optional(),
        action: ActionSchema.optional(),
      })
      .strict(),
  },
  TravellerPicker: {
    description: "Who is travelling and when.",
    props: z
      .object({
        title: z.string().max(80),
        adults: z.number().int().min(1).max(20),
        childAges: z.array(z.number().int().min(0).max(17)).max(10),
        startDate: isoDate.optional(),
        askDate: z.boolean(),
        submitLabel: z.string().max(30),
      })
      .strict(),
  },
  PriceBreakdown: {
    description: "A stored quote: price, deposit and balance only.",
    props: z
      .object({
        quoteId,
        tourId,
        tourName: z.string().max(120),
        startDate: isoDate,
        endDate: isoDate,
        travellers: z.string().max(80),
        priceUsd: z.number().int().positive(),
        depositUsd: z.number().int().positive(),
        balanceUsd: z.number().int().nonnegative(),
        balanceDueDate: isoDate.optional(),
        paymentTerms: z.enum(["full", "deposit"]),
        yearInferred: z.boolean(),
        action: ActionSchema.optional(),
      })
      .strict(),
  },
  HandoffNotice: {
    description: "No price can be shown; a specialist will confirm.",
    props: z
      .object({
        title: z.string().max(80),
        body: z.string().max(400),
        reference: z.string().regex(/^E-[A-Z0-9]{6,20}$/).optional(),
        actionLabel: z.string().max(40).optional(),
        action: ActionSchema.optional(),
      })
      .strict(),
  },
  BookingForm: {
    description: "Contact details and a test payment, posted straight to checkout.",
    props: z
      .object({
        quoteId,
        tourName: z.string().min(1).max(120),
        payNowUsd: z.number().int().positive().max(1_000_000),
        paymentTerms: z.enum(["full", "deposit"]),
      })
      .strict(),
  },
  ItineraryDay: {
    description: "One day of a published tour's itinerary, exactly as the published page has it.",
    props: z
      .object({
        tourId,
        tourName: z.string().min(1).max(120),
        day: z.number().int().min(1).max(30),
        title: z.string().min(1).max(120),
        summary: z.string().max(400).optional(),
        meals: z.string().max(80).optional(),
        accommodation: z.string().max(120).optional(),
        sourceId: z.string().max(80),
      })
      .strict(),
  },
  SourceCitation: {
    description: "The published sections an answer is based on.",
    props: z
      .object({
        sources: z
          .array(
            z
              .object({
                sourceId: z.string().max(80),
                title: z.string().max(120),
                section: z.string().max(80),
              })
              .strict(),
          )
          .min(1)
          .max(6),
      })
      .strict(),
  },
} satisfies CatalogDefinitions;

// --- Cross-field checks ------------------------------------------------------------
// The renderer library needs plain object schemas above, so the checks that span
// several fields live here and run in the renderers before anything is shown. Unknown
// keys (the resolved action, binding setters) are stripped, not rejected.

function isCalendarDate(iso: string): boolean {
  const [year, month, day] = iso.split("-").map(Number);
  const value = new Date(Date.UTC(year, month - 1, day));
  return value.getUTCFullYear() === year && value.getUTCMonth() === month - 1 && value.getUTCDate() === day;
}

export const checkedPriceBreakdown = miraDefinitions.PriceBreakdown.props
  .omit({ action: true })
  .strip()
  .superRefine((p, ctx) => {
    for (const field of ["startDate", "endDate", "balanceDueDate"] as const) {
      const value = p[field];
      if (value !== undefined && !isCalendarDate(value)) {
        ctx.addIssue({ code: z.ZodIssueCode.custom, path: [field], message: "not a calendar date" });
      }
    }
    if (p.endDate < p.startDate) {
      ctx.addIssue({ code: z.ZodIssueCode.custom, path: ["endDate"], message: "ends before it starts" });
    }
    if (p.depositUsd > p.priceUsd) {
      ctx.addIssue({ code: z.ZodIssueCode.custom, path: ["depositUsd"], message: "deposit exceeds the price" });
    }
    const expectedBalance = p.paymentTerms === "full" ? 0 : p.priceUsd - p.depositUsd;
    if (p.balanceUsd !== expectedBalance || p.balanceUsd !== p.priceUsd - p.depositUsd) {
      ctx.addIssue({ code: z.ZodIssueCode.custom, path: ["balanceUsd"], message: "balance does not add up" });
    }
    if (p.paymentTerms === "full" && p.balanceDueDate !== undefined) {
      ctx.addIssue({ code: z.ZodIssueCode.custom, path: ["balanceDueDate"], message: "no balance is due" });
    }
  });

export const checkedBookingForm = miraDefinitions.BookingForm.props.strip().superRefine((p, ctx) => {
  if (!p.tourName.trim()) {
    ctx.addIssue({ code: z.ZodIssueCode.custom, path: ["tourName"], message: "missing tour name" });
  }
});
