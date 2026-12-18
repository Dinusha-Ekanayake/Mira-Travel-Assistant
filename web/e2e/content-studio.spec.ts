import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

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

/** Sign an API client in as a staff user; writes need the CSRF header, as in the console. */
async function apiSignIn(api: APIRequestContext, user: "agent" | "approver", password: string) {
  const response = await api.post("/api/staff/login", {
    headers: { "x-mira-csrf": "1" },
    data: { username: user, password },
  });
  expect(response.ok()).toBe(true);
}

// Leave the shared API as it was: withdraw the page this run published (if it got that
// far) and send back a revision that is still waiting for approval.
test.afterAll(async ({ playwright }, testInfo) => {
  const password = process.env.MIRA_APPROVER_PASSWORD;
  if (!password || testInfo.project.use.isMobile) return;
  const api = await playwright.request.newContext({ baseURL: testInfo.project.use.baseURL });
  try {
    await apiSignIn(api, "approver", password);
    const revisions = await api.get("/api/staff/studio/revisions");
    if (revisions.ok()) {
      const waiting = ((await revisions.json()) as { revision_id: string; doc_id: string; status: string }[])
        .filter((r) => r.doc_id === DOC_ID && r.status === "in_review");
      for (const r of waiting) {
        await api.post(`/api/staff/studio/revisions/${r.revision_id}/reject`, {
          headers: { "x-mira-csrf": "1" },
          data: { note: "Test clean-up." },
        });
      }
    }
    const withdrawn = await api.post(`/api/staff/studio/documents/${DOC_ID}/rollback`, {
      headers: { "x-mira-csrf": "1" },
      data: { to_revision_id: null },
    });
    // 409: nothing of this run went live, so there is nothing to withdraw.
    expect([200, 404, 409]).toContain(withdrawn.status());
  } finally {
    await api.dispose();
  }
});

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

test("travellers can see the new three-digit tour as a card", async ({ page }) => {
  test.skip(!process.env.MIRA_APPROVER_PASSWORD, "MIRA_APPROVER_PASSWORD not set");
  // Contract: tour ids are T and two or three digits on every layer.
  await page.goto("/");
  const input = page.getByRole("textbox", { name: /Ask about a tour/ });
  await input.fill("Tell me about the Kalpitiya Lagoon Kayak Day");
  const send = page.getByRole("button", { name: "Send message" });
  await expect(send).toBeEnabled();
  await send.click();
  const card = page.locator(`article[data-tour-id="${DOC_ID}"]`).first();
  await expect(card).toBeVisible({ timeout: 45_000 });
  await expect(card).toContainText("Kalpitiya Lagoon Kayak Day");
  await expect(card.locator(`[data-source-id^="${DOC_ID}"]`)).toHaveCount(1);
});

test("studio API rejects anonymous callers", async ({ request }) => {
  const response = await request.get("/api/staff/studio/documents");
  expect(response.status()).toBe(401);
});
