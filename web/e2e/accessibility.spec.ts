import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { expect, test, type Page } from "@playwright/test";
import { ALL_PAGES } from "../src/navigation";
import { mockShell } from "./shell-fixture";

// Every page of the Control Center against the WCAG 2.1 A and AA rules of axe-core, in both themes, wide and on a phone; and
// no page shows a code of the server where words belong. Synthetic data: pages without data are checked in that state.
const AXE = readFileSync(createRequire(import.meta.url).resolve("axe-core/axe.min.js"), "utf8");
const RULES = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"];
type Violation = { id: string; nodes: { target: string[]; failureSummary?: string }[] };
declare global { interface Window { axe: { run: (root: Document, options: object) => Promise<{ violations: Violation[] }> } } }

async function violations(page: Page): Promise<string[]> {
  await page.evaluate(AXE);
  return page.evaluate(async (rules) => (await window.axe.run(document, { runOnly: { type: "tag", values: rules } })).violations
    .flatMap((found) => found.nodes.map((node) => `${found.id} ${node.target.join(" ")}: ${(node.failureSummary ?? "").replace(/\s+/g, " ").slice(0, 220)}`)), RULES);
}

/** Text in capitals with an underscore that is not marked as technical (code, pre, input). */
const rawCodes = (page: Page): Promise<string[]> => page.evaluate(() => {
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  const found: string[] = [];
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const parent = node.parentElement;
    if (!parent || parent.closest("code, pre, script, style, option") || parent.getClientRects().length === 0) continue;
    found.push(...(node.textContent?.match(/\b[A-Z]{2,}(?:_[A-Z0-9]+)+\b/g) ?? []));
  }
  return found;
});

for (const theme of ["dark", "light"] as const) {
  for (const width of [1366, 390]) {
    test(`every page follows the accessibility rules (${theme}, ${width} px)`, async ({ page }) => {
      test.setTimeout(180_000);
      await page.addInitScript((value) => window.localStorage.setItem("pados.preferences.v1", JSON.stringify({ locale: "zh-TW", theme: value })), theme);
      await mockShell(page);
      await page.setViewportSize({ width, height: 844 });
      const problems: string[] = [];
      for (const id of ALL_PAGES) {
        await page.goto(`/operator.html#/${id}`);
        if (!await page.locator("#main h1, #main h2").first().waitFor({ timeout: 5_000 }).then(() => true, () => false)) problems.push(`${id}: no heading`);
        await page.waitForLoadState("networkidle");
        problems.push(...(await violations(page)).map((text) => `${id}: ${text}`), ...(await rawCodes(page)).map((code) => `${id}: raw code ${code}`));
        const over = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
        if (over > 0) problems.push(`${id}: ${over} px too wide`);
      }
      expect(problems).toEqual([]);
    });
  }
}

test("the unpaired state and the Remote console follow the accessibility rules", async ({ page }) => {
  await mockShell(page, { paired: false });
  await page.goto("/operator.html#/identity");
  await expect(page.locator("input[name=pairing-code]")).toBeVisible();
  expect(await violations(page)).toEqual([]);
  await page.goto("/");
  await expect(page.locator("main, #root > *").first()).toBeVisible();
  expect(await violations(page)).toEqual([]);
});
