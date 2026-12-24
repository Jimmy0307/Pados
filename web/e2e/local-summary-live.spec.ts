import { test, expect, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { join } from "node:path";

// Unmocked: a real `pados serve`, PostgreSQL and the authorized local model. 摘要 → 檢視計畫 → 核准 → 草稿（不是可接受的結果）.
// scripts/dogfood/local_summary_e2e.py --playwright provides the environment; otherwise it is skipped.
const live = process.env.PADOS_E2E_SUMMARY_LIVE === "1";
const TEXT = "會議紀錄（虛構）：三月十二日的會議決定把倉庫盤點改為每週一次，由小林負責。上次盤點發現 37 箱標籤錯誤。"
  + "重新貼標預計需要兩週，期間暫停對外出貨。會議也討論了午餐供應商，沒有結論。";

function env(name: string): string {
  const value = process.env[name];
  if (!value) throw new Error(`${name} is required for the live summary spec`);
  return value;
}

function mintPairingCode(): string {
  const output = execFileSync(env("PADOS_E2E_PYTHON"), ["-m", "pados.cli.main", "device", "pair", "--json", "--base-url",
    env("PADOS_E2E_API_URL"), "--token-file", env("PADOS_E2E_TOKEN_FILE")], { encoding: "utf8", env: { ...process.env, PYTHONUTF8: "1" }, timeout: 60_000 });
  return String(JSON.parse(output.slice(output.indexOf("{"), output.lastIndexOf("}") + 1)).pairing_code);
}

async function shot(page: Page, name: string): Promise<void> {
  await page.screenshot({ path: join(env("PADOS_E2E_EVIDENCE_DIR"), `${name}.png`), fullPage: true });
}

test.describe("live local summary", () => {
  test.skip(!live, "set PADOS_E2E_SUMMARY_LIVE=1 with a live pados serve (see scripts/dogfood/local_summary_e2e.py)");

  test("the authorized local model drafts a summary that is only a draft", async ({ page }) => {
    test.setTimeout(400_000);
    await page.goto("/operator.html");
    await page.getByRole("button", { name: "Control Center" }).click();
    const nav = page.getByRole("navigation", { name: "控制中心導覽" });
    await nav.getByRole("button", { name: "專案 Projects" }).click();
    await page.locator("input[name=pairing-code]").fill(mintPairingCode());
    await page.locator("input[name=device-label]").fill("Playwright summary");
    await page.getByRole("button", { name: "配對這個瀏覽器", exact: true }).click();
    await expect(page.getByText("已配對為 Playwright summary（裝置 dev_").first()).toBeVisible({ timeout: 20_000 });

    // Off until a project is chosen, off for a project without authorization, on for the authorized one.
    await nav.getByRole("button", { name: "工作需求 → 執行" }).click();
    const kind = page.locator("select[name=work-kind]");
    const summary = kind.locator("option[value=SUMMARIZE]");
    await expect(summary).toHaveAttribute("disabled", "");
    const project = page.locator("select[name=project]");
    await project.selectOption({ label: `${env("PADOS_E2E_PROJECT_NAME")} B` });
    await expect(page.getByTestId("kind-refusal").filter({ hasText: "沒有可用的本機 AI 模型" })).toBeVisible({ timeout: 30_000 });
    await expect(summary).toHaveAttribute("disabled", "");
    await project.selectOption({ label: env("PADOS_E2E_PROJECT_NAME") });
    await expect(summary).not.toHaveAttribute("disabled", "", { timeout: 30_000 });
    await kind.selectOption("SUMMARIZE");
    await page.getByLabel("要摘要的文字").fill(TEXT);
    await shot(page, "01-summary-request");

    await page.getByRole("button", { name: "產生計畫", exact: true }).click();
    await expect(page.getByTestId("plan-source")).toContainText("本機 AI 模型");
    await expect(page.getByTestId("work-plan")).toContainText("PADOS：用本機模型摘要");
    await shot(page, "02-plan-review");
    await page.getByRole("button", { name: "核准", exact: true }).click();
    await expect(page.getByTestId("loop-status").locator('[data-code="COMPLETED"]').first()).toBeVisible({ timeout: 240_000 });

    // The draft carries a fact of the text, so the text did reach the model; it is labelled as a draft.
    await expect(page.getByTestId("summary-draft")).toContainText("37");
    await expect(page.getByTestId("summary-draft")).toContainText("未經驗證");
    await expect(page.getByTestId("work-draft")).toContainText("不會把它當成已接受的結果");
    await expect(page.getByRole("button", { name: "提交候選結果" })).toHaveCount(0);
    await shot(page, "03-draft");
    await page.setViewportSize({ width: 390, height: 844 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
    await shot(page, "04-phone-draft");
  });
});
