import { expect, test, type APIRequestContext, type Page, type Request } from "@playwright/test";

// Security and resilience contracts of the web tier: checkout retries never double
// charge, the staff proxy cannot be pointed elsewhere, and a forged visitor cookie never
// borrows someone else's identity.

const CHECKOUT = "**/api/checkout";

function keyOf(request: Request): string {
  return (request.postDataJSON() as { idempotency_key: string }).idempotency_key;
}

async function openBookingForm(page: Page) {
  await page.goto("/");
  const input = page.getByRole("textbox", { name: /Ask about a tour/ });
  await input.fill("How much is the Sigiriya day tour for 2 adults on 10 January 2027?");
  const send = page.getByRole("button", { name: "Send message" });
  await expect(send).toBeEnabled();
  await send.click();
  const card = page.locator("article.mira-price");
  await expect(card).toBeVisible({ timeout: 45_000 });
  await card.getByRole("button", { name: "Book this trip" }).click();
  const form = page.locator("form.mira-booking");
  await expect(form).toBeVisible({ timeout: 45_000 });
  await form.getByLabel("Lead traveller's name").fill("Test Traveller");
  await form.getByLabel("Email").fill("traveller@example.com");
  return form;
}

test.describe("checkout retries", () => {
  test.skip(({ isMobile }) => isMobile, "One browser is enough for the retry contract");

  test("a retry after a server error keeps the idempotency key", async ({ page }) => {
    const form = await openBookingForm(page);
    const keys: string[] = [];
    let calls = 0;
    await page.route(CHECKOUT, (route) => {
      keys.push(keyOf(route.request()));
      calls += 1;
      if (calls === 1) {
        return route.fulfill({ status: 502, contentType: "text/html", body: "<h1>Bad gateway</h1>" });
      }
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ status: "confirmed", message: "Booked: B-TEST0001.", booking_ref: "B-TEST0001" }),
      });
    });

    await form.getByRole("button", { name: /Pay/ }).click();
    const note = form.getByRole("alert");
    await expect(note).toHaveText("We couldn't confirm the result. Trying again is safe and won't charge you twice.");
    await expect(note).not.toContainText("Nothing has been charged");

    await form.getByRole("button", { name: "Try again" }).click();
    await expect(page.getByRole("status").filter({ hasText: "Booking confirmed" })).toBeVisible();
    expect(keys).toHaveLength(2);
    expect(keys[1]).toBe(keys[0]);
  });

  test("only a decline from the server starts a new attempt", async ({ page }) => {
    const form = await openBookingForm(page);
    const keys: string[] = [];
    await page.route(CHECKOUT, (route) => {
      keys.push(keyOf(route.request()));
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ status: "declined", message: "Your card was declined.", retry_allowed: true }),
      });
    });

    await form.getByRole("button", { name: /Pay/ }).click();
    await expect(form.getByRole("alert")).toHaveText("Your card was declined.");
    await form.getByRole("button", { name: "Try again" }).click();
    await expect.poll(() => keys.length).toBe(2);
    expect(keys[1]).not.toBe(keys[0]);
  });

  test("rate limits and validation errors get their own messages", async ({ page }) => {
    const form = await openBookingForm(page);
    const keys: string[] = [];
    const answers: { status: number; headers: Record<string, string>; body: unknown }[] = [
      { status: 429, headers: { "retry-after": "30" }, body: { detail: "Too many requests." } },
      { status: 422, headers: {}, body: { detail: [{ msg: "invalid" }] } },
    ];
    await page.route(CHECKOUT, (route) => {
      keys.push(keyOf(route.request()));
      const answer = answers[Math.min(keys.length - 1, answers.length - 1)];
      return route.fulfill({
        status: answer.status,
        headers: answer.headers,
        contentType: "application/json",
        body: JSON.stringify(answer.body),
      });
    });

    await form.getByRole("button", { name: /Pay/ }).click();
    await expect(form.getByRole("alert")).toContainText("Too many attempts");
    await expect(form.getByRole("alert")).toContainText("30 seconds");
    await form.getByRole("button", { name: "Try again" }).click();
    await expect(form.getByRole("alert")).toHaveText("Some details weren't accepted. Check them and try again.");
    expect(new Set(keys).size).toBe(1);
  });
});

test.describe("staff proxy", () => {
  // Paths a client sends as they are (they are not dot segments to a URL parser) but
  // that a naive decode would turn into "..", "/" or "\\". None may reach the API.
  const ENCODED = [
    "/api/staff/%2e%2e%2f%2e%2e%2fhealth",
    "/api/staff/enquiries%2F..%2F..%2Fhealth",
    "/api/staff/x/..%2f..%2fhealth",
    "/api/staff/..%5C..%5Chealth",
    "/api/staff/%252e%252e/health",
  ];

  for (const path of ENCODED) {
    test(`rejects the encoded path ${path}`, async ({ request }) => {
      const response = await request.get(path);
      expect([400, 404]).toContain(response.status());
      if (response.status() === 404) {
        expect(await response.json()).toEqual({ detail: "Not found." }); // our allowlist, not the API
      }
    });
  }
});

/** The `mira_visitor` value a response sets, if any. */
function visitorCookie(headers: { name: string; value: string }[]): string | undefined {
  for (const header of headers) {
    if (header.name.toLowerCase() !== "set-cookie") continue;
    const match = /(?:^|\n)mira_visitor=([^;\n]+)/.exec(header.value);
    if (match) return match[1];
  }
  return undefined;
}

async function info(api: APIRequestContext, cookie?: string) {
  return api.get("/api/copilotkit/info", { headers: cookie ? { cookie: `mira_visitor=${cookie}` } : {} });
}

test.describe("visitor identity", () => {
  test("a tampered visitor cookie gets a fresh identity", async ({ playwright }, testInfo) => {
    // A fresh client per call, so no cookie jar adds or replaces what is sent.
    const client = () => playwright.request.newContext({ baseURL: testInfo.project.use.baseURL });

    const first = await client();
    const issued = visitorCookie((await info(first)).headersArray());
    await first.dispose();
    expect(issued).toMatch(/^v-[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/);
    const [id, mac] = issued!.split(".");

    // The genuine cookie is accepted as it is.
    const genuine = await client();
    expect(visitorCookie((await info(genuine, issued)).headersArray())).toBeUndefined();
    await genuine.dispose();

    // A forged signature, or someone else's id with this signature, is replaced.
    const flipped = `${mac.slice(0, -1)}${mac.endsWith("A") ? "B" : "A"}`;
    for (const forged of [`${id}.${flipped}`, `v-${"x".repeat(32)}.${mac}`, "%E0%A4%A"]) {
      const tampered = await client();
      const replaced = visitorCookie((await info(tampered, forged)).headersArray());
      await tampered.dispose();
      expect(replaced, forged).toBeDefined();
      expect(replaced).not.toBe(forged);
      expect(replaced!.split(".")[0]).not.toBe(id);
    }

    // Reading the consent setting with a forged cookie sees a stranger: nothing opted in.
    const reader = await client();
    const consent = await reader.get("/api/visitor/consent", { headers: { cookie: `mira_visitor=${id}.${flipped}` } });
    expect(await consent.json()).toEqual({ consent: false });
    await reader.dispose();
  });
});
