import { expect, test } from "@playwright/test";

// Phase 1 exit criterion: one A2UI card and its action reach the browser through AG-UI.
test("tour card renders from the catalogue and its action reaches the agent", async ({
  page,
}, testInfo) => {
  await page.goto("/");
  const input = page.getByRole("textbox", { name: /Ask about a tour/ });
  await input.fill("Tell me about the Sigiriya day tour");
  const send = page.getByRole("button", { name: "Send message" });
  await expect(send).toBeEnabled(); // the chat is connected to the agent
  await send.click();

  const card = page.getByRole("article", { name: /Sigiriya and Minneriya Day Tour from Kandy/ });
  await expect(card).toBeVisible();
  await expect(card.getByText(/Source: T01#/)).toBeVisible();
  await page.screenshot({ path: testInfo.outputPath("tour-card.png"), fullPage: true });

  await card.getByRole("button", { name: "Choose this tour" }).click();
  await expect(page.getByText(/is selected\./)).toBeVisible();
  await page.screenshot({ path: testInfo.outputPath("after-action.png"), fullPage: true });
});
