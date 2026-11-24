import { expect, test, type Page, type Route } from "@playwright/test";

// UI-DROPPED-STREAM: the agent stream fails mid-turn. The chat must say what is safe,
// offer a way on, show no raw error, and stay usable. No model is needed: the run
// request is intercepted in the browser.

const RUN = /\/api\/copilotkit\/.*agent\/mira\/run/;

async function open(page: Page) {
  // Wait until the chat has connected to the agent; earlier input is not sent.
  const connected = page.waitForResponse((r) => r.url().endsWith("/api/copilotkit/info"));
  await page.goto("/");
  await connected;
}

async function send(page: Page, text: string) {
  const input = page.getByPlaceholder("Ask about a tour, or tell me who is travelling");
  await input.fill(text);
  await input.press("Enter");
}

async function expectFriendlyNotice(page: Page) {
  const notice = page.getByRole("alert").filter({ hasText: "lost the connection" });
  await expect(notice).toBeVisible();
  await expect(notice).toContainText("Nothing has been booked or charged");
  // Only the traveller-facing page: dev-only overlays (Next.js issues, CopilotKit
  // inspector) legitimately show the raw error to the developer and never ship.
  const conversation = page.getByRole("region", { name: "Conversation with Mira" });
  await expect(conversation.getByText(/TypeError|Failed to fetch|ECONN|upstream closed|stack/i)).toHaveCount(0);
  return notice;
}

test("a network failure mid-turn shows a safe retry message", async ({ page }) => {
  await open(page);
  await page.route(RUN, (route: Route) => route.abort("connectionreset"));
  await send(page, "Tell me about the Sigiriya day tour");
  const notice = await expectFriendlyNotice(page);

  await notice.getByRole("button", { name: "Dismiss" }).click();
  await expect(notice).toHaveCount(0);
  await expect(page.getByPlaceholder("Ask about a tour, or tell me who is travelling")).toBeEditable();
});

test("a stream cut off after it started shows the same message", async ({ page }) => {
  await open(page);
  await page.route(RUN, (route: Route) =>
    route.fulfill({
      status: 200,
      headers: { "content-type": "text/event-stream" },
      // Starts a run and a reply, then the connection closes with no finish event.
      body:
        'data: {"type":"RUN_STARTED","threadId":"t","runId":"r"}\n\n' +
        'data: {"type":"RUN_ERROR","message":"upstream closed"}\n\n',
    }),
  );
  await send(page, "Hello");
  await expectFriendlyNotice(page);
});
