import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

// UI-MOBILE-KEYBOARD: both Playwright projects (desktop and Pixel 7) run this file.
// Automated WCAG 2.2 AA scan of the traveller and staff pages, keyboard-only use of
// the traveller page, and no horizontal scrolling on a phone.

const WCAG = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];
// Dev-only overlays (Next.js issues badge, CopilotKit inspector) never ship.
const DEV_ONLY = ["nextjs-portal", "cpk-web-inspector"];

async function scan(page: Page) {
  // One exclude() per selector: axe reads an array as a shadow-DOM path, not a list.
  const builder = DEV_ONLY.reduce((b, selector) => b.exclude(selector), new AxeBuilder({ page }));
  const results = await builder.withTags(WCAG).analyze();
  const summary = results.violations.map(
    (v) => `${v.id} (${v.impact}): ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`,
  );
  expect(summary).toEqual([]);
}

async function openChat(page: Page) {
  const connected = page.waitForResponse((r) => r.url().endsWith("/api/copilotkit/info"));
  await page.goto("/");
  await connected;
  await page.waitForLoadState("networkidle"); // let late UI (notices, overlays) settle
}

test("traveller page passes an automated WCAG 2.2 AA scan", async ({ page }) => {
  await openChat(page);
  await scan(page);
});

test("staff sign-in page passes an automated WCAG 2.2 AA scan", async ({ page }) => {
  await page.goto("/staff");
  await expect(page.getByLabel("Username")).toBeVisible();
  await scan(page);
});

test("traveller page works from the keyboard alone", async ({ page, isMobile }) => {
  test.skip(isMobile, "Phones have no Tab key; the mobile project covers layout instead");
  await openChat(page);
  const consent = page.getByLabel("Personalise suggestions");
  const input = page.getByPlaceholder("Ask about a tour, or tell me who is travelling");

  // Tab order reaches the consent switch and then the message box, each visibly focused.
  let reachedConsent = false;
  for (let i = 0; i < 15 && !(await input.evaluate((el) => el === document.activeElement)); i++) {
    await page.keyboard.press("Tab");
    if (await consent.evaluate((el) => el === document.activeElement)) {
      reachedConsent = true;
      const outline = await consent.evaluate((el) => getComputedStyle(el).outlineStyle);
      expect(outline).not.toBe("none");
      await page.keyboard.press("Space");
      await expect(consent).toBeChecked();
      await page.keyboard.press("Space");
      await expect(consent).not.toBeChecked();
    }
  }
  expect(reachedConsent).toBe(true);
  await expect(input).toBeFocused();
  await page.keyboard.type("Hello");
  await expect(input).toHaveValue("Hello");
});

test("no horizontal scrolling at phone width", async ({ page, isMobile }) => {
  test.skip(!isMobile, "Layout check for the phone project");
  for (const path of ["/", "/staff"]) {
    await page.goto(path);
    await page.waitForLoadState("networkidle");
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow, path).toBeLessThanOrEqual(0);
  }
});
