import assert from "node:assert/strict";
import { describe, test } from "node:test";

import { checkedBookingForm, checkedPriceBreakdown } from "../src/mira/catalog/definitions.ts";
import { formatDate, formatUsd } from "../src/mira/catalog/format.ts";

const deposit = {
  quoteId: "Q-ABC123",
  tourId: "T01",
  tourName: "Hill Country Explorer",
  startDate: "2027-03-01",
  endDate: "2027-03-07",
  travellers: "2 adults",
  priceUsd: 2000,
  depositUsd: 500,
  balanceUsd: 1500,
  balanceDueDate: "2027-02-01",
  paymentTerms: "deposit" as const,
  yearInferred: false,
};

describe("checkedPriceBreakdown", () => {
  test("a consistent deposit quote passes", () => {
    assert.ok(checkedPriceBreakdown.safeParse(deposit).success);
  });

  test("a consistent full-payment quote passes", () => {
    const full = { ...deposit, depositUsd: 2000, balanceUsd: 0, paymentTerms: "full" as const };
    delete (full as Partial<typeof full>).balanceDueDate;
    assert.ok(checkedPriceBreakdown.safeParse(full).success);
  });

  const broken: Record<string, Partial<typeof deposit>> = {
    "an impossible date": { startDate: "2027-02-30" },
    "an end before the start": { endDate: "2027-02-28" },
    "a deposit above the price": { depositUsd: 2500, balanceUsd: -500 },
    "a balance that does not add up": { balanceUsd: 1400 },
  };
  for (const [label, change] of Object.entries(broken)) {
    test(`${label} is rejected`, () => {
      assert.equal(checkedPriceBreakdown.safeParse({ ...deposit, ...change }).success, false);
    });
  }

  test("a full-payment quote with a balance due date is rejected", () => {
    const full = { ...deposit, depositUsd: 2000, balanceUsd: 0, paymentTerms: "full" as const };
    assert.equal(checkedPriceBreakdown.safeParse(full).success, false);
  });
});

describe("checkedBookingForm", () => {
  const form = { quoteId: "Q-ABC123", tourName: "Hill Country Explorer", payNowUsd: 500, paymentTerms: "deposit" };

  test("a complete form passes", () => {
    assert.ok(checkedBookingForm.safeParse(form).success);
  });

  test("a blank tour name is rejected", () => {
    assert.equal(checkedBookingForm.safeParse({ ...form, tourName: "   " }).success, false);
  });
});

describe("display formatting", () => {
  test("whole US dollars with grouping", () => {
    assert.match(formatUsd(12345), /^US\$12,345$|^\$12,345$/);
  });

  test("ISO dates are shown in UTC, never shifted a day", () => {
    assert.match(formatDate("2027-03-01"), /^Mon,? 1 March 2027$/);
  });
});
