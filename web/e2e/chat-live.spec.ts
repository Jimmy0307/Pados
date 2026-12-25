import { test, expect, type Page } from "@playwright/test";
import { openMenu } from "./navigation";
import { execFileSync } from "node:child_process";
import { join } from "node:path";

// Unmocked: a real `pados serve`, PostgreSQL and the authorized local model. Ask, reload the page in mid-answer, stop.
// scripts/dogfood/chat_e2e.py --playwright provides the environment; otherwise it is skipped.
const live = process.env.PADOS_E2E_CHAT_LIVE === "1";
const LONG = "Write the numbers from one to three hundred in English words, separated by commas. Write nothing else.";

function env(name: string): string {
  const value = process.env[name];
  if (!value) throw new Error(`${name} is required for the live chat spec`);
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

const nav = (page: Page, name: string) => page.getByRole("navigation", { name: "控制中心導覽" }).getByRole("button", { name, exact: true });

async function openChat(page: Page): Promise<void> {
  await page.goto("operator.html");
  await page.getByRole("button", { name: "Control Center" }).click();
  await nav(page, "AI 對話").click();
}

test.describe("live AI chat", () => {
  test.skip(!live, "set PADOS_E2E_CHAT_LIVE=1 with a live pados serve (see scripts/dogfood/chat_e2e.py)");

  test("a real answer streams, survives a reload, and stops when asked", async ({ page }) => {
    test.setTimeout(400_000);
    await openChat(page);
    await page.locator("input[name=pairing-code]").fill(mintPairingCode());
    await page.locator("input[name=device-label]").fill("Playwright chat");
    await page.getByRole("button", { name: "配對這個瀏覽器", exact: true }).click();
    await expect(page.getByText("已配對為 Playwright chat（裝置 dev_").first()).toBeVisible({ timeout: 20_000 });
    const project = page.locator("select[name=chat-project]");
    await project.selectOption({ label: `${env("PADOS_E2E_PROJECT_NAME")} B` });
    await expect(page.getByText("目前沒有模型可以在這個專案回答。")).toBeVisible({ timeout: 30_000 });
    await project.selectOption({ label: env("PADOS_E2E_PROJECT_NAME") });

    await page.locator("select[name=chat-context]").selectOption("SELECTED");
    await page.getByRole("checkbox", { name: "plan.md" }).check();
    await page.locator("textarea[name=question]").fill("Who is responsible for the stock count? Cite the source.");
    await page.getByRole("button", { name: "送出" }).click();
    const answer = page.locator(".chat-answer").last();
    await expect(answer.getByTestId("answer-state")).toHaveText("已完成", { timeout: 120_000 });
    await expect(answer).toContainText("Tanaka");
    await expect(answer.getByTestId("unverified-label")).toBeVisible();
    await expect(answer.getByTestId("chat-citations").locator("[data-status=GIVEN]").first()).toContainText("plan.md");
    await expect(answer.getByTestId("answer-usage")).toContainText("測量值");
    await shot(page, "01-answer");

    // Reload in mid-answer: the text so far comes back, and the answer goes on.
    await page.getByRole("button", { name: "新對話" }).click();
    await page.locator("select[name=chat-context]").selectOption("OFF");
    await page.locator("textarea[name=question]").fill(LONG);
    await page.getByRole("button", { name: "送出" }).click();
    await expect(answer).toContainText(/one, two, three/i, { timeout: 120_000 });
    await openChat(page);
    await project.selectOption({ label: env("PADOS_E2E_PROJECT_NAME") });
    await page.getByTestId("chat-conversations").getByRole("button", { name: /^Write the numbers/ }).first().click();
    await expect(answer).toContainText(/one, two, three/i, { timeout: 30_000 });
    await expect(answer.getByTestId("answer-state")).toHaveText("回答中");
    const before = (await answer.locator(".product-md-preview").innerText()).length;
    await expect.poll(async () => (await answer.locator(".product-md-preview").innerText()).length, { timeout: 30_000 }).toBeGreaterThan(before);
    await answer.getByRole("button", { name: "停止", exact: true }).click();
    await expect(answer.getByTestId("answer-state")).toHaveText("已由您停止", { timeout: 20_000 });
    await expect(answer.getByTestId("chat-partial")).toBeVisible();
    await shot(page, "02-stopped");

    await page.setViewportSize({ width: 390, height: 844 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
    await shot(page, "03-phone");
    await page.setViewportSize({ width: 1280, height: 900 });

    await openMenu(page);
    await nav(page, "模型管理").click();
    await page.getByRole("button", { name: "尋找模型" }).click();
    await expect(page.locator("[data-step=READY]")).toHaveCount(1, { timeout: 60_000 });
    await shot(page, "04-models");
    await openMenu(page);
    await nav(page, "AI 容量與用量").click();
    await expect(page.getByTestId("usage-by-model")).toContainText(env("PADOS_E2E_MODEL"));
    await expect(page.getByTestId("capacity")).toContainText("GiB");
    await shot(page, "05-usage");
  });
});
