import { expect, test } from "@playwright/test";

// R1 -> booking -> R7: a traveller gets an exact quote, books it with a test card, and the
// team sees the same quote (with staff-only cost and margin) in the enquiry queue.
test.describe.configure({ mode: "serial" });

let quoteId = "";

test("traveller quotes, books and pays with a test card", async ({ page }, testInfo) => {
  await page.goto("/");
  const input = page.getByRole("textbox", { name: /Ask about a tour/ });
  await input.fill("How much is the Sigiriya day tour for 2 adults on 10 January 2027?");
  const send = page.getByRole("button", { name: "Send message" });
  await expect(send).toBeEnabled();
  await send.click();

  const card = page.locator("article.mira-price");
  await expect(card).toBeVisible({ timeout: 45_000 });
  await expect(card).toContainText("$315");
  quoteId = (await card.getAttribute("data-quote-id")) ?? "";
  expect(quoteId).toMatch(/^Q-/);

  await card.getByRole("button", { name: "Book this trip" }).click();
  const form = page.locator("form.mira-booking");
  await expect(form).toBeVisible({ timeout: 45_000 });
  await expect(form).toContainText("$315");

  // Validation runs before anything is sent.
  await form.getByRole("button", { name: /Pay/ }).click();
  await expect(form.getByText("Enter a valid email address.")).toBeVisible();

  await form.getByLabel("Lead traveller's name").fill("Test Traveller");
  await form.getByLabel("Email").fill("traveller@example.com");
  await form.getByRole("button", { name: /Pay/ }).click();
  const confirmed = page.getByRole("status").filter({ hasText: "Booking confirmed" });
  await expect(confirmed).toBeVisible();
  await expect(confirmed).toContainText(/B-[A-Z0-9]+/);
  await page.screenshot({ path: testInfo.outputPath("booked.png"), fullPage: true });

  // Contact details never enter the conversation.
  await expect(page.getByText("traveller@example.com")).toHaveCount(0);
});

test("staff see the quote with cost, margin and lines", async ({ page }, testInfo) => {
  test.skip(!process.env.MIRA_AGENT_PASSWORD, "MIRA_AGENT_PASSWORD not set");
  test.skip(!quoteId, "needs the quote from the traveller test");
  await page.goto("/staff");
  await page.getByLabel("Username").fill("agent");
  await page.getByLabel("Password").fill(process.env.MIRA_AGENT_PASSWORD ?? "");
  await page.getByRole("button", { name: "Sign in" }).click();

  const queue = page.getByRole("navigation", { name: "Enquiries" });
  await expect(queue).toBeVisible();
  // Open the enquiry for the quote booked above, not whichever enquiry is first.
  await queue.locator(`button[data-quote-id="${quoteId}"]`).first().click();
  const detail = page.getByRole("region", { name: "Enquiry detail" });
  await expect(detail).toContainText(quoteId);
  await expect(detail).toContainText(/gross profit/);
  await expect(detail.getByRole("table")).toBeVisible();

  await detail.getByLabel("Add a note").fill("Called the traveller to confirm pickup.");
  await detail.getByRole("button", { name: "Add note" }).click();
  await expect(detail.getByRole("listitem").filter({ hasText: "Called the traveller to confirm pickup." })).toBeVisible();
  await expect(detail.getByText("No notes yet.")).toHaveCount(0);
  await page.screenshot({ path: testInfo.outputPath("staff.png"), fullPage: true });
});

test("staff API rejects anonymous callers", async ({ request }) => {
  const response = await request.get("/api/staff/enquiries");
  expect(response.status()).toBe(401);
});
