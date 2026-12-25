import { test, expect, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { join } from "node:path";

// Unmocked: a real `pados serve` with its PostgreSQL behind the Vite proxy; run by scripts/dogfood/research_schedule_e2e.py
// --playwright, which has imported two synthetic documents. A person does both parts by hand and gives every approval.
function env(name: string): string {
  const value = process.env[name];
  if (!value) throw new Error(`${name} is required for the live research spec`);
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

const go = (page: Page, name: string): Promise<void> => page.getByRole("navigation", { name: "控制中心導覽" }).getByRole("button", { name, exact: true }).click();

async function start(page: Page, name: string): Promise<void> {
  page.on("dialog", (dialog) => void dialog.accept());
  await page.goto("operator.html");
  await page.getByRole("button", { name: "Control Center" }).click();
  await go(page, name);
  await page.locator("input[name=pairing-code]").fill(mintPairingCode());
  await page.locator("input[name=device-label]").fill("Playwright research");
  await page.getByRole("button", { name: "配對這個瀏覽器", exact: true }).click();
  await page.locator("select[name=work-project]").selectOption({ label: env("PADOS_E2E_PROJECT_NAME") });
}

async function approve(page: Page): Promise<void> {
  await page.getByRole("button", { name: "核准", exact: true }).click();
  await expect(page.getByTestId("loop-status").locator("[data-code]")).toHaveAttribute("data-code", "COMPLETED", { timeout: 90_000 });
}

test.use({ actionTimeout: 30_000, viewport: WIDE });
test.describe("research and schedules by hand", () => {
  test.skip(!process.env.PADOS_E2E_RESEARCH_LIVE, "needs a live pados serve (see scripts/dogfood/research_schedule_e2e.py)");

  test("a question becomes a report with sources", async ({ page }) => {
    test.setTimeout(400_000);
    const question = "花園的堆肥能保水嗎？";
    await start(page, "研究");
    const form = page.getByTestId("research-new");
    await form.locator("input[name=research-question]").fill(question);
    await form.locator("input[name=hypotheses-0-statement]").fill("加了堆肥的土壤較能保水");
    await form.locator("input[name=hypotheses-0-terms]").fill("compost");
    await expect(form.locator(".kind-documents input[type=checkbox]").first()).toBeVisible();
    for (const box of await form.locator(".kind-documents input[type=checkbox]").all()) await box.check();
    await form.getByRole("button", { name: "建立研究專題" }).click();
    await page.getByRole("button", { name: "確認問題" }).click();
    const back = async (): Promise<void> => { await go(page, "研究"); await page.locator("select[name=work-project]").selectOption({ label: env("PADOS_E2E_PROJECT_NAME") });
      await page.getByTestId("research-campaign").getByRole("button", { name: question }).click(); };
    await page.locator("[data-step=RESEARCH_FIND_PASSAGES]").click();
    await approve(page);
    await back();
    await page.getByRole("button", { name: "顯示段落" }).click();
    const passages = page.getByTestId("research-passages").getByRole("button", { name: "加入為引文" });
    await expect(passages.first()).toBeVisible();
    while (await passages.count()) await passages.first().click();
    const dossier = page.getByTestId("research-dossier");
    await expect(dossier.locator("select[name=evidence-0-stance]")).toHaveValue("OPEN");
    await dossier.locator("select[name=evidence-0-stance]").selectOption("FOR");
    const stances = dossier.locator("select[name^=evidence-][name$=-stance]");
    for (let at = 1; at < await stances.count(); at += 1) await stances.nth(at).selectOption("AGAINST");
    await dossier.getByRole("button", { name: "儲存研究資料" }).click();
    await expect(dossier).toContainText("研究資料已儲存");
    await shots(page, "research-campaign");
    await page.locator("[data-step=RESEARCH_REPORT]").click();
    await approve(page);
    await page.getByTestId("run-output").filter({ hasText: "research-report.md" }).getByRole("button", { name: "檢視 research-report.md" }).click();
    await expect(page.getByTestId("file-viewer")).toContainText("[E1]");
    await shots(page, "research-report");
    await page.getByTestId("file-viewer").getByRole("button", { name: "關閉" }).click();
    await back();
    await expect(page.getByTestId("research-budget")).toContainText("已使用 2 個");
  });

  test("a schedule asks, is seen everywhere, and runs after the approval", async ({ page }) => {
    test.setTimeout(400_000);
    await start(page, "排程");
    const form = page.getByTestId("schedule-form");
    const due = new Date(Date.now() + 75_000);
    const two = (value: number): string => String(value).padStart(2, "0");
    await form.locator("input[name=schedule-title]").fill("手動排程");
    await form.locator("select[name=schedule-kind]").selectOption("CHECK_LINKS");
    await form.locator("input[name=schedule-zone]").fill("UTC");
    await form.locator("input[name=schedule-at]").fill(`${two(due.getUTCHours())}:${two(due.getUTCMinutes())}`);
    await form.locator("input[name=schedule-max]").fill("3");
    await form.getByRole("button", { name: "建立排程" }).click();
    const card = page.getByTestId("schedule").filter({ hasText: "手動排程" });
    await expect(card.getByTestId("schedule-next").getByRole("listitem").first()).toBeVisible();
    await expect(page.getByTestId("schedule-runner")).toHaveAttribute("data-state", "WORKING");
    await expect(card.locator('[data-state="ASKED"]')).toContainText("等待您核准", { timeout: 150_000 });
    await shots(page, "schedules");
    await go(page, "今天");
    await expect(page.getByTestId("schedules-soon")).toContainText("手動排程");
    await shots(page, "today");
    await go(page, "執行監看");
    await expect(page.getByTestId("schedules-soon")).toContainText("等待您核准");
    await go(page, "待我決定");
    await expect(page.getByTestId("decision-schedule").filter({ hasText: "手動排程" })).toBeVisible();
    await shots(page, "decisions");
    await go(page, "排程");
    await page.locator("select[name=work-project]").selectOption({ label: env("PADOS_E2E_PROJECT_NAME") });
    await card.getByRole("button", { name: "開啟需求" }).click();
    await approve(page);
    await go(page, "排程");
    await page.locator("select[name=work-project]").selectOption({ label: env("PADOS_E2E_PROJECT_NAME") });
    await expect(card.locator('[data-state="STARTED"]').getByRole("button", { name: "開啟執行" })).toBeVisible({ timeout: 30_000 });
    await card.getByRole("button", { name: "暫停", exact: true }).click();
    await expect(card.getByRole("button", { name: "繼續", exact: true })).toBeVisible();
  });
});
