import { expect, test, type Page } from "@playwright/test";

// Content studio (R8) in a real browser: an agent drafts a page, the checks block an
// embedded price, the fixed draft pauses for approval, and only the approver publishes.
test.describe.configure({ mode: "serial" });
test.skip(({ isMobile }) => isMobile, "Staff tools are a desktop workflow");

const DOC_ID = `T${Math.floor(100 + Math.random() * 899)}`; // unique per run on a shared API

const PAGE = `---
id: "${DOC_ID}"
type: "tour"
title: "Kalpitiya Lagoon Kayak Day"
status: "published"
last_updated: "2026-11-23"
category: "Day tour"
duration: "1 day"
start: "Kalpitiya"
destinations: ["kalpitiya"]
---

# Kalpitiya Lagoon Kayak Day

Paddle the calm Kalpitiya lagoon at sunrise with a local guide.

## Inclusions
- Guide
`;

async function signIn(page: Page, user: "agent" | "approver") {
  const password = user === "agent" ? process.env.MIRA_AGENT_PASSWORD : process.env.MIRA_APPROVER_PASSWORD;
  await page.goto("/staff");
  await page.getByLabel("Username").fill(user);
  await page.getByLabel("Password").fill(password ?? "");
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("tab", { name: "Content studio" }).click();
}

test("agent drafts, checks block a price, and the fixed draft waits for approval", async ({ page }) => {
  test.skip(!process.env.MIRA_AGENT_PASSWORD, "MIRA_AGENT_PASSWORD not set");
  await signIn(page, "agent");
  await page.getByRole("button", { name: "New page" }).click();
  await page.getByLabel(/Page source/).fill(PAGE + "\nOnly USD 49 per person!\n");
  await page.getByRole("button", { name: "Save draft" }).click();

  const detail = page.getByRole("region", { name: "Studio detail" });
  await expect(detail.getByRole("heading", { name: `${DOC_ID} · v1` })).toBeVisible();
  await expect(detail.getByLabel("Check results")).toContainText("embedded_price");
  await expect(detail.getByRole("button", { name: "Send for approval" })).toBeDisabled();

  await detail.getByLabel("Page source").fill(PAGE);
  await detail.getByRole("button", { name: "Save and re-check" }).click();
  await expect(detail.getByLabel("Check results")).not.toContainText("embedded_price");
  await expect(detail.getByLabel("Check results")).toContainText("no_costing_row");
  await detail.getByRole("button", { name: "Send for approval" }).click();
  await expect(detail.getByText("Awaiting approval")).toBeVisible();
  // The agent cannot publish.
  await expect(detail.getByRole("button", { name: "Approve and publish" })).toHaveCount(0);
});

test("approver publishes and the page goes live", async ({ page }, testInfo) => {
  test.skip(!process.env.MIRA_APPROVER_PASSWORD, "MIRA_APPROVER_PASSWORD not set");
  await signIn(page, "approver");
  const queue = page.getByRole("navigation", { name: "Content" });
  await queue.getByRole("button", { name: new RegExp(`${DOC_ID} v1 · awaiting approval`) }).click();
  const detail = page.getByRole("region", { name: "Studio detail" });
  await expect(detail.getByText("Kalpitiya Lagoon Kayak Day").first()).toBeVisible();
  await detail.getByLabel(/Note/).fill("Checked against the supplier brief.");
  await detail.getByRole("button", { name: "Approve and publish" }).click();
  await expect(detail.getByText("Live", { exact: true })).toBeVisible();
  await expect(queue.getByRole("button", { name: new RegExp(`^${DOC_ID}\\s*Kalpitiya`) })).toContainText("v1");
  await page.screenshot({ path: testInfo.outputPath("studio.png"), fullPage: true });
});

test("studio API rejects anonymous callers", async ({ request }) => {
  const response = await request.get("/api/staff/studio/documents");
  expect(response.status()).toBe(401);
});
