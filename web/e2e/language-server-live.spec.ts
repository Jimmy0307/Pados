// SPDX-License-Identifier: AGPL-3.0-only
// Unmocked: a person asks a real language server two questions in the browser, against a real `pados serve` with its step driver
// on. Run by scripts/dogfood/language_server_e2e.py --playwright.
import { expect, test, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { join } from "node:path";

function env(name: string): string {
  const value = process.env[name];
  if (!value) throw new Error(`${name} is required for the live language server spec`);
  return value;
}

function mintPairingCode(): string {
  const output = execFileSync(env("PADOS_E2E_PYTHON"), ["-m", "pados.cli.main", "device", "pair", "--json", "--base-url",
    env("PADOS_E2E_API_URL"), "--token-file", env("PADOS_E2E_TOKEN_FILE")], { encoding: "utf8", env: { ...process.env, PYTHONUTF8: "1" }, timeout: 60_000 });
  return String(JSON.parse(output.slice(output.indexOf("{"), output.lastIndexOf("}") + 1)).pairing_code);
}

const shot = (page: Page, name: string) => page.screenshot({ path: join(env("PADOS_E2E_EVIDENCE_DIR"), `${name}.png`), fullPage: true });

async function menu(page: Page, name: string): Promise<void> {
  await page.getByRole("navigation", { name: "控制中心導覽" }).getByRole("button", { name, exact: true }).click();
}

async function ask(page: Page, kind: string, title: string, fill: () => Promise<void>): Promise<void> {
  await menu(page, "工作需求 → 執行");
  await page.locator("select[name=project]").selectOption({ label: env("PADOS_E2E_PROJECT_NAME") });
  await page.locator("select[name=work-kind]").selectOption(kind);
  await page.getByLabel("標題", { exact: true }).fill(title);
  await fill();
  await page.getByRole("button", { name: "產生計畫", exact: true }).click();
  await expect(page.getByTestId("work-plan")).toContainText(kind);
  await shot(page, `${kind}-request`);
  await page.getByRole("button", { name: "核准", exact: true }).click();
  await expect(page.getByTestId("loop-status").locator("[data-code]")).toHaveAttribute("data-code", "COMPLETED", { timeout: 180_000 });
}

test.use({ actionTimeout: 30_000 });
test.skip(!process.env.PADOS_E2E_LANGUAGE_SERVER_LIVE, "run by scripts/dogfood/language_server_e2e.py");

async function pair(page: Page, label: string): Promise<void> {
  await page.goto("/operator.html");
  await page.getByRole("button", { name: "Control Center" }).click();
  await menu(page, "工作需求 → 執行");
  await page.locator("input[name=pairing-code]").fill(mintPairingCode());
  await page.locator("input[name=device-label]").fill(label);
  await page.getByRole("button", { name: "配對這個瀏覽器", exact: true }).click();
  await expect(page.getByText(`已配對為 ${label}（裝置 dev_`).first()).toBeVisible({ timeout: 20_000 });
}

test("a person finds the uses of a name and the problems of a folder", async ({ page }) => {
  test.setTimeout(600_000);
  await pair(page, "Playwright language server");
  const viewer = page.getByTestId("file-viewer");

  await ask(page, "CODE_NAME_PLACES", "total 用在哪裡", async () => {
    await page.locator("select[name=input-server]").selectOption("pyright");
    await page.locator("input[name=input-file]").fill("shop/order.py");
    await page.locator("input[name=input-line]").fill("3");
    await page.locator("input[name=input-name]").fill("total");
    await page.setViewportSize({ width: 390, height: 844 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    await shot(page, "name-places-form-390");
    await page.setViewportSize({ width: 1280, height: 800 });
  });
  await page.getByRole("button", { name: "檢視 name-places.md" }).click();
  await expect(viewer).toContainText("Pyright");
  await expect(viewer.getByRole("cell", { name: "shop/late.py", exact: true }).first()).toBeVisible();
  await shot(page, "name-places-report");
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await shot(page, "name-places-report-390");
  await viewer.getByRole("button", { name: "關閉" }).click();
  await page.setViewportSize({ width: 1280, height: 800 });

  await ask(page, "CODE_PROBLEMS", "shop 的問題", async () => {
    await page.locator("select[name=input-server]").selectOption("pyright");
    await page.locator("textarea[name=input-paths]").fill("shop");
  });
  await page.getByRole("button", { name: "檢視 problems.md" }).click();
  await expect(viewer.getByRole("cell", { name: "reportAssignmentType", exact: true })).toBeVisible();
  await shot(page, "problems-report");
});
