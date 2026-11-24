import { expect, test } from "@playwright/test";

// Browsing consent (bonus): off by default, remembered for this browser, and switchable
// off again. Runs without a model; the switch talks to the API only.
test("personalisation is opt-in and can be withdrawn", async ({ page }) => {
  await page.goto("/");
  const toggle = page.getByLabel("Personalise suggestions");
  await expect(toggle).not.toBeChecked();
  await expect(page.getByText("Off: suggestions use tour links only.")).toBeVisible();

  await toggle.check();
  await expect(page.getByText("Uses tours you view here.", { exact: false })).toBeVisible();
  await page.reload();
  await expect(page.getByLabel("Personalise suggestions")).toBeChecked(); // same browser

  await page.getByLabel("Personalise suggestions").uncheck();
  await expect(page.getByText("Off: suggestions use tour links only.")).toBeVisible();
  const state = await page.request.get("/api/visitor/consent");
  expect(await state.json()).toEqual({ consent: false });
});

test("reading the setting does not create a visitor cookie", async ({ request }) => {
  const response = await request.get("/api/visitor/consent");
  expect(await response.json()).toEqual({ consent: false });
  expect(response.headers()["set-cookie"]).toBeUndefined();
  expect(response.headers()["cache-control"]).toContain("no-store");
});
