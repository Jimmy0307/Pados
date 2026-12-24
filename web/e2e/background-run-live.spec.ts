// SPDX-License-Identifier: AGPL-3.0-only
// Unmocked: a real `pados serve` with its step driver on. Run by scripts/dogfood/background_run_e2e.py --playwright:
//   before  an 8D request is written, approved and started; the browser closes at once
//   after   the server was restarted; a new browser finds the finished report by the request, and never stepped the run
import { expect, test, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { join } from "node:path";

const part = process.env.PADOS_E2E_BACKGROUND_LIVE;
const TITLE = "外殼刮痕 8D";

function env(name: string): string {
  const value = process.env[name];
  if (!value) throw new Error(`${name} is required for the live background spec`);
  return value;
}

function mintPairingCode(): string {
  const output = execFileSync(env("PADOS_E2E_PYTHON"), ["-m", "pados.cli.main", "device", "pair", "--json", "--base-url",
    env("PADOS_E2E_API_URL"), "--token-file", env("PADOS_E2E_TOKEN_FILE")], { encoding: "utf8", env: { ...process.env, PYTHONUTF8: "1" }, timeout: 60_000 });
  return String(JSON.parse(output.slice(output.indexOf("{"), output.lastIndexOf("}") + 1)).pairing_code);
}

const shot = (page: Page, name: string) => page.screenshot({ path: join(env("PADOS_E2E_EVIDENCE_DIR"), `${name}.png`), fullPage: true });

async function start(page: Page, label: string, name: string): Promise<string[]> {
  const steps: string[] = [];
  page.on("request", (request) => { if (request.method() === "POST" && /\/control\/loops\/[^/]+\/step$/.test(request.url())) steps.push(request.url()); });
  await page.goto("/operator.html");
  await page.getByRole("button", { name: "Control Center" }).click();
  await page.getByRole("navigation", { name: "控制中心導覽" }).getByRole("button", { name, exact: true }).click();
  await page.locator("input[name=pairing-code]").fill(mintPairingCode());
  await page.locator("input[name=device-label]").fill(label);
  await page.getByRole("button", { name: "配對這個瀏覽器", exact: true }).click();
  await expect(page.getByText(`已配對為 ${label}（裝置 dev_`).first()).toBeVisible({ timeout: 20_000 });
  return steps;
}

test.use({ actionTimeout: 30_000 });
test.describe("a run without a page", () => {
  test.skip(!part, "set PADOS_E2E_BACKGROUND_LIVE=before|after (see scripts/dogfood/background_run_e2e.py)");

  test("before: approve and close the browser", async ({ page }) => {
    test.skip(part !== "before", "the other part");
    test.setTimeout(180_000);
    const steps = await start(page, "Playwright background before", "工作需求 → 執行");
    await page.locator("select[name=project]").selectOption({ label: env("PADOS_E2E_PROJECT_NAME") });
    await page.locator("select[name=work-kind]").selectOption("EIGHT_D_REPORT");
    await page.getByLabel("標題").fill(TITLE);
    for (let row = 0; row < 8; row += 1) {
      if (row) await page.getByRole("button", { name: "新增一列" }).click();
      await page.locator(`select[name=facts-${row}-section]`).selectOption(`D${row + 1}`);
      await page.locator(`input[name=facts-${row}-fact]`).fill(`第 ${row + 1} 項已記錄的事實`);
    }
    await page.getByRole("button", { name: "產生計畫", exact: true }).click();
    await expect(page.getByTestId("work-plan")).toContainText("EIGHT_D_REPORT");
    await shot(page, "01-request");
    const started = page.waitForResponse((response) => /\/control\/work-requests\/[^/]+\/start$/.test(response.url()) && response.ok());
    await page.getByRole("button", { name: "核准", exact: true }).click();
    await started;
    await page.close();
    expect(steps).toEqual([]);
  });

  test("after: the finished result is there", async ({ page }) => {
    test.skip(part !== "after", "the other part");
    test.setTimeout(180_000);
    const steps = await start(page, "Playwright background after", "專案 Projects");
    await page.getByRole("button", { name: new RegExp(env("PADOS_E2E_PROJECT_NAME")) }).first().click();
    await page.getByTestId("project-requests").locator(".control-row", { hasText: TITLE }).getByRole("button", { name: "開啟需求" }).click();
    await expect(page.getByTestId("loop-status").locator("[data-code]")).toHaveAttribute("data-code", "COMPLETED", { timeout: 60_000 });
    await page.getByTestId("run-output").filter({ hasText: "8d-report.md" }).getByRole("button", { name: "檢視 8d-report.md" }).click();
    await expect(page.getByTestId("file-viewer").getByTestId("markdown-preview")).toContainText("第 8 項已記錄的事實");
    await page.getByTestId("file-viewer").getByRole("button", { name: "關閉" }).click();
    await expect(page.getByRole("button", { name: "提交候選結果" })).toBeEnabled();
    await shot(page, "02-result-after-restart");
    await page.setViewportSize({ width: 390, height: 844 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    await shot(page, "03-result-390");
    expect(steps).toEqual([]);
  });
});
