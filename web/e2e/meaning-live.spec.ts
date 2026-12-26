// SPDX-License-Identifier: AGPL-3.0-only
// Unmocked: scripts/dogfood/meaning_e2e.py starts PADOS with the real embedding model. The question shares no word with the passage.
import { expect, test } from "@playwright/test";
import { env, fitsPhone, live, pairBrowser, shot } from "./live-pairing";
import { openPage } from "./navigation";

test.describe("live search by meaning", () => {
  test.skip(!live, "started by scripts/dogfood/meaning_e2e.py");

  test("a question in other words finds the passage, and its evidence opens", async ({ page }) => {
    test.setTimeout(180_000);
    await pairBrowser(page, "Playwright meaning");
    await openPage(page, "knowledge");
    await page.locator("select[name=knowledge-project]").selectOption({ label: env("PADOS_E2E_PROJECT_NAME") });
    const search = page.getByTestId("knowledge-search");
    await search.locator("input[type=search]").fill(env("PADOS_E2E_QUESTION"));
    await search.getByRole("button", { name: "搜尋文件", exact: true }).click();
    const first = search.getByTestId("knowledge-hit").first();
    await expect(first.locator(".knowledge-quote")).toHaveText(env("PADOS_E2E_EXPECTED"), { timeout: 60_000 });
    await expect(search).toContainText("依關鍵字與語意搜尋。");
    await first.getByRole("button").first().click();
    await expect(search.getByTestId("knowledge-evidence").locator("mark")).toContainText(env("PADOS_E2E_EXPECTED"));
    await shot(page, "01-found-by-meaning");
    await fitsPhone(page);
  });
});
