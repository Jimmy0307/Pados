// SPDX-License-Identifier: AGPL-3.0-only
// Unmocked: scripts/dogfood/picture_e2e.py starts PADOS and a real local model with sight. The digits are drawn anew for each run; neither
// the name of the file nor the question says them.
import { expect, test } from "@playwright/test";
import { env, fitsPhone, live, pairBrowser, shot } from "./live-pairing";
import { openPage } from "./navigation";

test.describe("live question about a picture", () => {
  test.skip(!live, "started by scripts/dogfood/picture_e2e.py");

  test("the model reads what only the picture says", async ({ page }) => {
    test.setTimeout(300_000);
    await pairBrowser(page, "Playwright picture");
    await openPage(page, "chat");
    await page.locator("select[name=chat-project]").selectOption({ label: env("PADOS_E2E_PROJECT_NAME") });
    await page.locator("select[name=chat-context]").selectOption("OFF");
    await page.locator("input[name=pictures]").setInputFiles(env("PADOS_E2E_PICTURE"));
    await expect(page.getByTestId("chat-pictures").locator("figure img")).toBeVisible({ timeout: 30_000 });
    await page.locator("textarea[name=question]").fill("Which digits are in the picture? Write only the digits.");
    await page.getByRole("button", { name: "送出" }).click();
    const answer = page.locator(".chat-answer").last();
    await expect(answer.getByTestId("answer-state")).toHaveText("已完成", { timeout: 240_000 });
    await expect(answer).toContainText(env("PADOS_E2E_DIGITS"));
    await shot(page, "01-picture-answer");
    await fitsPhone(page);
  });
});
