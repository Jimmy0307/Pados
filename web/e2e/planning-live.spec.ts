import { test, expect, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { join } from "node:path";

// Unmocked: a real `pados serve`, its PostgreSQL and the Vite proxy; run by scripts/dogfood/planning_e2e.py --playwright,
// which has filled two projects. Every page is also photographed at 1366 and at 390 pixels.
function env(name: string): string {
  const value = process.env[name];
  if (!value) throw new Error(`${name} is required for the live planning spec`);
  return value;
}

function mintPairingCode(): string {
  const output = execFileSync(env("PADOS_E2E_PYTHON"), ["-m", "pados.cli.main", "device", "pair", "--json", "--base-url",
    env("PADOS_E2E_API_URL"), "--token-file", env("PADOS_E2E_TOKEN_FILE")], { encoding: "utf8", env: { ...process.env, PYTHONUTF8: "1" }, timeout: 60_000 });
  return String(JSON.parse(output.slice(output.indexOf("{"), output.lastIndexOf("}") + 1)).pairing_code);
}

const WIDE = { width: 1366, height: 768 }, PHONE = { width: 390, height: 844 };

async function shots(page: Page, name: string): Promise<void> {
  for (const size of [PHONE, WIDE]) {
    await page.setViewportSize(size);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), `${name} at ${size.width}`).toBe(true);
    await page.screenshot({ path: join(env("PADOS_E2E_EVIDENCE_DIR"), `${name}-${size.width}.png`), fullPage: true });
  }
}

async function go(page: Page, name: string): Promise<void> {
  await page.getByRole("navigation", { name: "控制中心導覽" }).getByRole("button", { name, exact: true }).click();
}

test.use({ actionTimeout: 30_000, viewport: WIDE });
test("the planning pages by hand", async ({ page }) => {
  test.skip(!process.env.PADOS_E2E_PLANNING_LIVE, "needs a live pados serve (see scripts/dogfood/planning_e2e.py)");
  test.setTimeout(300_000);
  const project = env("PADOS_E2E_PROJECT_NAME"), other = env("PADOS_E2E_OTHER_PROJECT_NAME");
  page.on("dialog", (dialog) => void dialog.accept());
  await page.goto("/operator.html");
  await page.getByRole("button", { name: "Control Center" }).click();
  await go(page, "今天");
  await page.locator("input[name=pairing-code]").fill(mintPairingCode());
  await page.locator("input[name=device-label]").fill("Playwright planning");
  await page.getByRole("button", { name: "配對這個瀏覽器", exact: true }).click();
  await expect(page.getByTestId("today-suggested")).toBeVisible({ timeout: 20_000 });
  await shots(page, "today");

  await go(page, "看板");
  await page.locator("select[name=work-project]").selectOption({ label: project });
  const column = (state: string) => page.locator(`[data-column="${state}"]`);
  await column("READY").locator('[data-card="寄送手冊"]').dragTo(column("RUNNING"));
  await expect(page.getByTestId("board-answer")).toContainText("PADOS 不會執行");
  await shots(page, "board");
  await column("READY").locator('[data-card="寄送手冊"]').dragTo(column("DONE"));
  await expect(column("DONE").locator('[data-card="寄送手冊"]')).toBeVisible();
  await page.getByRole("combobox", { name: "將「寄送手冊」移到" }).selectOption("READY");
  await expect(column("READY").locator('[data-card="寄送手冊"]')).toBeVisible();

  await column("READY").getByRole("button", { name: "寄送手冊", exact: true }).click();
  const editor = page.getByTestId("task-editor");
  const start = await editor.locator("input[name=task-due]").inputValue();
  await editor.locator("input[name=task-start]").fill(start);
  await editor.locator("input[name=task-owner]").fill("物流組");
  await editor.getByRole("button", { name: "儲存", exact: true }).click();
  await expect(editor.getByRole("button", { name: "儲存", exact: true })).toBeDisabled();
  await page.getByTestId("goal-links").getByRole("button", { name: "關聯到其他目標或專案" }).click();
  const form = page.getByTestId("link-form");
  await form.locator("select[name=link-relation]").selectOption("RELATED_TO");
  await form.locator("select[name=link-project]").selectOption({ label: other });
  await form.locator("select[name=link-goal]").selectOption({ label: "印刷廠的準備" });
  await form.getByRole("button", { name: "加入關聯" }).click();
  await expect(form).toBeHidden();
  await expect(page.getByTestId("goal-links").getByRole("listitem")).toContainText("印刷廠的準備");
  await shots(page, "goal");

  await go(page, "時程");
  await expect(page.getByTestId("timeline-chart")).toBeVisible();
  await shots(page, "timeline-chart");
  await page.getByRole("button", { name: "表格", exact: true }).click();
  await expect(page.locator('[data-row="寄送手冊"]')).toContainText("確認紙張");
  await shots(page, "timeline-table");

  await go(page, "搜尋");
  await page.locator("input[name=search-query]").fill("手冊");
  await page.locator("input[name=search-query]").press("Enter");
  await expect(page.getByTestId("search-tasks")).toContainText("寄送手冊");
  await shots(page, "search");

  await go(page, "專案 Projects");
  await page.getByRole("button", { name: `開啟 ${other}` }).or(page.getByTestId("project-tools")).first().waitFor();
  if (await page.getByTestId("project-tools").isVisible()) await page.locator(".product-back").click();
  await page.getByRole("button", { name: `開啟 ${project}` }).click();
  const tools = page.getByTestId("project-tools");
  const saved = page.waitForEvent("download");
  await tools.getByRole("button", { name: "匯出計畫（JSON）" }).click();
  const file = await (await saved).path();
  await page.locator(".product-back").click();
  await page.getByRole("button", { name: `開啟 ${other}` }).click();
  await tools.locator("input[name=plan-file]").setInputFiles({ name: "plan.json", mimeType: "application/json", buffer: (await import("node:fs")).readFileSync(file) });
  await expect(page.getByTestId("import-preview")).toContainText("出版使用手冊");
  await shots(page, "import");
  await page.getByTestId("import-preview").getByRole("button", { name: "匯入" }).click();
  await expect(tools).toContainText("新目標都是草稿");
  await tools.getByRole("button", { name: "封存專案" }).click();
  await expect(tools.getByRole("button", { name: "還原專案" })).toBeVisible();
  await page.locator(".product-back").click();
  await expect(page.getByTestId("project-list")).not.toContainText(other);
});
