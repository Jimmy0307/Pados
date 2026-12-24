// SPDX-License-Identifier: AGPL-3.0-only
// Unmocked: a person makes a data summary and a Word file in the browser, against a real `pados serve` with its step driver
// on. Run by scripts/dogfood/kinds_e2e.py --playwright.
import { expect, test, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { delimiter, join } from "node:path";

function env(name: string): string {
  const value = process.env[name];
  if (!value) throw new Error(`${name} is required for the live kinds spec`);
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
  await expect(page.getByTestId("loop-status").locator("[data-code]")).toHaveAttribute("data-code", "COMPLETED", { timeout: 90_000 });
}

test.use({ actionTimeout: 30_000 });
test.skip(!process.env.PADOS_E2E_KINDS_LIVE, "run by scripts/dogfood/kinds_e2e.py");

async function pair(page: Page, label: string): Promise<void> {
  await page.goto("/operator.html");
  await page.getByRole("button", { name: "Control Center" }).click();
  await menu(page, "工作需求 → 執行");
  await page.locator("input[name=pairing-code]").fill(mintPairingCode());
  await page.locator("input[name=device-label]").fill(label);
  await page.getByRole("button", { name: "配對這個瀏覽器", exact: true }).click();
  await expect(page.getByText(`已配對為 ${label}（裝置 dev_`).first()).toBeVisible({ timeout: 20_000 });
}

test("a table becomes a report with a chart, and a text becomes a Word file", async ({ page }) => {
  test.setTimeout(300_000);
  await pair(page, "Playwright kinds");

  await ask(page, "DATA_SUMMARY", "溫度紀錄", () => page.locator("textarea[name=input-table]").fill(`機台,溫度\n${Array.from({ length: 24 }, (_, n) => `${n % 3 ? "甲" : "乙"},${180 + (n % 6)}`).join("\n")}`));
  const viewer = page.getByTestId("file-viewer");
  await page.getByRole("button", { name: "檢視 summary.md" }).click();
  await expect(viewer.getByRole("cell", { name: "182.5", exact: true }).first()).toBeVisible();
  await shot(page, "summary-report");
  await viewer.getByRole("button", { name: "關閉" }).click();
  await page.getByRole("button", { name: "檢視 chart-02.svg" }).click();
  await expect.poll(() => viewer.getByRole("img").evaluate((image: HTMLImageElement) => image.naturalWidth)).toBe(640);
  await page.setViewportSize({ width: 390, height: 844 });
  await shot(page, "summary-chart-390");
  await viewer.getByRole("button", { name: "關閉" }).click();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.setViewportSize({ width: 1280, height: 800 });

  await ask(page, "TEXT_TO_WORD", "交接說明", () => page.locator("textarea[name=input-source]").fill("# 步驟\n\n1. 停機\n2. 通知維修\n"));
  const saved = page.waitForEvent("download");
  await page.getByRole("button", { name: "儲存檔案 document.docx" }).click();
  const path = await (await saved).path();
  const file = readFileSync(path);
  expect(file.subarray(0, 4)).toEqual(Buffer.from("PK\u0003\u0004"));
  expect(file.toString("utf8")).toContain("通知維修");
});

test("a drawing is imported, reported and compared with its next version", async ({ page }) => {
  test.setTimeout(300_000);
  await pair(page, "Playwright drawings");
  const [first, second] = env("PADOS_E2E_DRAWINGS").split(delimiter);
  await menu(page, "知識庫 (Knowledge)");
  await page.locator("select[name=knowledge-project]").selectOption({ label: env("PADOS_E2E_PROJECT_NAME") });
  const files = page.getByTestId("knowledge-import").locator("input[type=file]");
  await files.setInputFiles({ name: "底座.dwg", mimeType: "application/octet-stream", buffer: Buffer.from("AC1032") });
  await expect(page.getByRole("alert").filter({ hasText: "PADOS 不讀取 DWG" })).toBeVisible();
  await shot(page, "drawing-dwg-refused");
  await files.setInputFiles(first);
  await page.getByTestId("knowledge-import").getByRole("button", { name: "匯入", exact: true }).click();
  const documents = page.getByTestId("knowledge-documents");
  await documents.getByRole("button", { name: /底座/ }).first().click({ timeout: 60_000 });
  await documents.getByText("加入新版本").click();
  await documents.locator("input[type=file]").setInputFiles(second);
  await documents.getByRole("button", { name: "匯入為新版本" }).click();
  await expect(documents.getByTestId("knowledge-version")).toHaveCount(2, { timeout: 60_000 });
  await shot(page, "drawing-imported");

  const viewer = page.getByTestId("file-viewer");
  await ask(page, "DRAWING_REPORT", "讀取底座圖面", () => page.getByTestId("input-drawing").getByRole("checkbox", { name: /底座/ }).check());
  await page.getByRole("button", { name: "檢視 report.md" }).click();
  await expect(viewer.getByRole("cell", { name: "120 G6", exact: true })).toBeVisible();
  await expect(viewer).toContainText("3DSOLID");
  await shot(page, "drawing-report");
  await viewer.getByRole("button", { name: "關閉" }).click();
  await page.getByRole("button", { name: "檢視 preview.svg" }).click();
  await expect.poll(() => viewer.getByRole("img").evaluate((image: HTMLImageElement) => image.naturalWidth)).toBeGreaterThan(100);
  await shot(page, "drawing-preview");
  await viewer.getByRole("button", { name: "關閉" }).click();

  await ask(page, "DRAWING_COMPARE", "比較底座的兩個版本", async () => {
    for (const name of ["before", "after"]) await page.getByTestId(`input-${name}`).getByRole("checkbox", { name: /底座/ }).check();
    await page.getByTestId("input-before").getByRole("combobox").selectOption("1");
    await page.setViewportSize({ width: 390, height: 844 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    await shot(page, "drawing-compare-form-390");
    await page.setViewportSize({ width: 1280, height: 800 });
  });
  await page.getByRole("button", { name: "檢視 comparison.md" }).click();
  await expect(viewer.getByRole("cell", { name: "底座 C", exact: true })).toBeVisible();
  await shot(page, "drawing-comparison");
});
