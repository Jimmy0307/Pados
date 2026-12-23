import { test, expect, type Page, type Request } from "@playwright/test";
import { openMenu } from "./navigation";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { join } from "node:path";

// Unmocked: a real `pados serve`, its PostgreSQL and the Vite proxy; a paired browser session is the only credential.
// Two parts with a restart of the server between them, run by scripts/dogfood/work_management_e2e.py --playwright:
//   before  project → broken document → goal → tasks → dependency (a cycle is refused) → plan → approve → start → monitor
//   after   everything is still there → next step → it stops → decision and recovery → fix → new plan → completed → result
const part = process.env.PADOS_E2E_WORK_LIVE;
const BROKEN = "# 使用指南\n\n更多內容見[安裝步驟](missing-install.md)。\n";
const FIXED = "# 使用指南\n\n請先閱讀[專案說明](README.md)。\n";
const GOAL = "使用手冊沒有壞連結";

function env(name: string): string {
  const value = process.env[name];
  if (!value) throw new Error(`${name} is required for the live work spec`);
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

async function go(page: Page, name: string): Promise<void> {
  await openMenu(page);
  await page.getByRole("navigation", { name: "控制中心導覽" }).getByRole("button", { name, exact: true }).click();
}

type Watch = { writes: Request[]; leaks: string[]; controlValue: string };

async function start(page: Page, label: string): Promise<Watch> {
  const watch: Watch = { writes: [], leaks: [], controlValue: readFileSync(env("PADOS_E2E_TOKEN_FILE"), "utf8").trim() };
  page.on("dialog", (dialog) => void dialog.accept());
  page.on("request", (request) => { if (request.method() !== "GET" && /\/control\//.test(request.url())) watch.writes.push(request); });
  page.on("response", async (response) => { if ((await response.text().catch(() => "")).includes(watch.controlValue)) watch.leaks.push(response.url()); });
  await page.goto("/operator.html");
  await page.getByRole("button", { name: "Control Center" }).click();
  await go(page, "專案 Projects");
  await page.locator("input[name=pairing-code]").fill(mintPairingCode());
  await page.locator("input[name=device-label]").fill(label);
  await page.getByRole("button", { name: "配對這個瀏覽器", exact: true }).click();
  await expect(page.getByText(`已配對為 ${label}（裝置 dev_`).first()).toBeVisible({ timeout: 20_000 });
  return watch;
}

function onlySession(watch: Watch): void {
  expect(watch.writes.length).toBeGreaterThan(3);
  expect(watch.writes.every((request) => request.headers()["x-pados-control-token"] === undefined && Boolean(request.headers()["x-pados-csrf"]))).toBe(true);
  expect(watch.leaks).toEqual([]);
}

async function openGoal(page: Page): Promise<void> {
  await go(page, "目標與任務");
  // The page remembers the goal that was open; after a restart of the browser it starts with the list.
  await expect(page.getByTestId("goal-tasks").or(page.getByTestId("goal-list"))).toBeVisible();
  if (await page.getByTestId("goal-tasks").isVisible()) return;
  await page.locator(".work-project select").selectOption({ label: env("PADOS_E2E_PROJECT_NAME") });
  await page.getByTestId("goal-list").getByRole("button", { name: GOAL }).click();
  await expect(page.getByTestId("goal-tasks")).toBeVisible();
}

const task = (page: Page, title: string) => page.locator(`[data-task="${title}"]`);
async function addTask(page: Page, title: string, kind?: string): Promise<void> {
  const form = page.getByTestId("new-task");
  await form.locator("input[name=task-title]").fill(title);
  if (kind) await form.locator("select[name=task-kind]").selectOption({ label: kind });
  await form.getByRole("button", { name: "新增任務" }).click();
  await expect(task(page, title)).toBeVisible();
}
async function waitFor(page: Page, title: string, other: string): Promise<void> {
  await task(page, title).locator(".map-row-main").click();
  await page.getByTestId("task-dependencies").locator("select").selectOption({ label: other });
  await page.getByTestId("task-dependencies").getByRole("button", { name: "加入相依" }).click();
}

test.use({ actionTimeout: 30_000 });
test.describe("live web work loop", () => {
  test.skip(!part, "set PADOS_E2E_WORK_LIVE=before|after with a live pados serve (see scripts/dogfood/work_management_e2e.py)");

  test("before the restart: from a goal to a started run", async ({ page }) => {
    test.skip(part !== "before", "the other part");
    test.setTimeout(300_000);
    const watch = await start(page, "Playwright work before");
    await page.getByLabel("名稱").fill(env("PADOS_E2E_PROJECT_NAME"));
    await page.getByRole("button", { name: "建立專案", exact: true }).click();
    await page.locator("input[name=document-path]").fill("guide.md");
    await page.locator("textarea[name=document-content]").fill(BROKEN);
    await page.getByRole("button", { name: "儲存 Markdown" }).click();
    await expect(page.getByText(/^已儲存 guide\.md/)).toBeVisible();

    await go(page, "目標與任務");
    await page.locator(".work-project select").selectOption({ label: env("PADOS_E2E_PROJECT_NAME") });
    const form = page.getByTestId("new-goal");
    await form.locator("input[name=objective]").fill(GOAL);
    await form.locator("textarea[name=outcomes]").fill("每份文件的連結都能開啟");
    await form.locator("textarea[name=criteria]").fill("連結檢查沒有發現問題");
    await form.getByRole("button", { name: "建立目標" }).click();
    await addTask(page, "檢查所有連結");
    await addTask(page, "發布前再檢查一次");
    await addTask(page, "通知同事", "我自己處理");

    await waitFor(page, "發布前再檢查一次", "檢查所有連結");
    await expect(task(page, "發布前再檢查一次")).toHaveAttribute("data-state", "BLOCKED");
    await waitFor(page, "檢查所有連結", "發布前再檢查一次");
    await expect(page.getByText("這些任務會永遠互相等待：")).toBeVisible();
    await expect(page.getByTestId("refusal-detail")).toContainText("檢查所有連結 → 發布前再檢查一次");
    await shot(page, "01-goal-tasks-refused-cycle");
    await page.getByTestId("goal-tasks").getByRole("button", { name: "再試一次" }).or(page.getByTestId("task-panel").getByRole("button", { name: "再試一次" })).first().click();

    await page.getByRole("button", { name: "確認目標" }).click();
    await expect(page.getByTestId("goal-status").locator('[data-code="APPROVED"]').first()).toBeVisible();
    await expect(page.getByTestId("plan-steps").getByRole("listitem")).toHaveCount(2);
    await expect(page.getByTestId("plan-left-out")).toContainText("通知同事");
    await page.getByRole("button", { name: "提出計畫", exact: true }).click();
    await expect(page.getByTestId("plan-current")).toHaveAttribute("data-state", "WAITING_APPROVAL");

    await go(page, "待我決定");
    const decision = page.locator("[data-testid=decision][data-where=CONTROL_CENTER]", { hasText: env("PADOS_E2E_PROJECT_NAME") });
    await expect(decision).toContainText("檢查所有連結");
    await shot(page, "02-decision-queue-plan");
    await decision.getByRole("button", { name: "核准", exact: true }).click();
    await expect(decision).toHaveCount(0);

    await openGoal(page);
    await expect(page.getByTestId("plan-current")).toHaveAttribute("data-state", "APPROVED");
    await page.getByRole("button", { name: "開始執行", exact: true }).click();
    await expect(page.getByTestId("plan-current")).toHaveAttribute("data-state", "RUNNING");

    await go(page, "工作心智圖 (Work Map)");
    await expect(page.getByTestId("work-map-canvas")).toContainText("發布前再檢查一次");
    await shot(page, "03-work-map-goals");
    await go(page, "執行監看");
    const run = page.getByTestId("monitor-open").getByTestId("run").filter({ hasText: env("PADOS_E2E_PROJECT_NAME") });
    await expect(run).toHaveAttribute("data-state", "RUNNING");
    await expect(run).toContainText("1. 檢查所有連結 (0 / 2)");
    await expect(run.getByRole("button", { name: "暫停" })).toBeDisabled();  // needs the control token; the page says so
    await expect(run).toContainText("pados loop pause --loop-id");
    await shot(page, "04-monitor-running");
    onlySession(watch);
  });

  test("after the restart: continue, decide, recover, finish", async ({ page }) => {
    test.skip(part !== "after", "the other part");
    test.setTimeout(420_000);
    const watch = await start(page, "Playwright work after");
    const project = env("PADOS_E2E_PROJECT_NAME");
    await go(page, "執行監看");
    const run = page.getByTestId("run").filter({ hasText: project });
    await expect(run).toHaveAttribute("data-state", "RUNNING");
    await run.getByRole("button", { name: "執行下一步" }).click();
    for (let turn = 0; turn < 8 && !(await stopped(page, project)); turn += 1) await run.getByRole("button", { name: "執行下一步" }).click({ timeout: 60_000 });

    await go(page, "待我決定");
    await expect(page.locator("[data-testid=decision][data-where=RECOVERY]", { hasText: project })).toBeVisible();
    await go(page, "問題與復原");
    const problem = page.getByTestId("recovery-item").filter({ hasText: project });
    await expect(problem).toHaveCount(1);
    await expect(problem.locator("code").first()).not.toBeEmpty();
    await shot(page, "05-recovery");
    await problem.getByRole("button", { name: "取消執行" }).click();
    await expect(problem).toHaveCount(0);

    await go(page, "專案 Projects");
    await page.getByTestId("project-list").getByRole("button", { name: project }).click();
    await page.getByTestId("project-documents").getByRole("button", { name: "編輯 guide.md" }).click();
    await expect(page.locator("textarea[name=document-content]")).toHaveValue(BROKEN);
    await page.locator("textarea[name=document-content]").fill(FIXED);
    await page.getByRole("button", { name: "儲存 Markdown" }).click();
    await expect(page.getByText(/^已儲存 guide\.md/)).toBeVisible();

    await openGoal(page);
    await expect(task(page, "通知同事")).toHaveAttribute("data-state", "READY");
    await expect(task(page, "檢查所有連結")).toHaveAttribute("data-state", "FAILED");  // it ran, and it found the broken link
    await page.getByRole("button", { name: /^提出(計畫|新的修訂)$/ }).click();
    await page.getByTestId("plan-current").getByRole("button", { name: "核准", exact: true }).click();
    await page.getByRole("button", { name: "開始執行", exact: true }).click();
    await page.getByTestId("plan-current").getByRole("button", { name: "開啟這次執行" }).click();
    await expect(page.getByTestId("loop-status")).toBeVisible();
    await finishRun(page);
    await expect(page.getByTestId("loop-status").locator('[data-code="COMPLETED"]').first()).toBeVisible();
    await page.getByRole("button", { name: "提交候選結果" }).click();
    await expect(page.getByTestId("candidate-waiting")).toContainText("等待您以 WebAuthn step-up 做出決策");

    await go(page, "待我決定");
    const result = page.locator("[data-testid=decision][data-where=REMOTE_CONSOLE]", { hasText: project });
    await expect(result.getByRole("link", { name: "在 Remote 主控台決策" })).toBeVisible();
    await expect(result.getByRole("button", { name: "核准", exact: true })).toHaveCount(0);
    await shot(page, "06-result-needs-step-up");

    await openGoal(page);
    await expect(task(page, "檢查所有連結")).toHaveAttribute("data-state", "DONE");
    await expect(task(page, "發布前再檢查一次")).toHaveAttribute("data-state", "DONE");
    await task(page, "通知同事").locator(".map-row-main").click();
    await page.getByRole("button", { name: "我已完成", exact: true }).click();
    await expect(task(page, "通知同事")).toHaveAttribute("data-state", "DONE");
    await shot(page, "07-goal-done");

    await go(page, "設定");
    await expect(page.getByTestId("setting-PADOS_LOG_LEVEL")).toContainText("在此頁儲存");  // saved before the restart, in use now
    await expect(page.getByTestId("setting-PADOS_LOG_LEVEL").getByRole("button")).toBeDisabled();  // a session only reads
    await shot(page, "08-settings");
    await page.setViewportSize({ width: 390, height: 844 });
    await page.locator(".nav-menu").click();
    await shot(page, "09-phone-menu");
    onlySession(watch);
  });
});

/** Waits until the last step is answered: the run stopped, or its step button is back. */
async function stopped(page: Page, project: string): Promise<boolean> {
  await expect(page.locator(".product-actions button:disabled", { hasText: "執行下一步" })).toHaveCount(0, { timeout: 60_000 });
  await page.getByRole("button", { name: "重新整理" }).click();
  await page.waitForTimeout(500);
  return (await page.getByTestId("run").filter({ hasText: project }).getAttribute("data-state")) !== "RUNNING";
}

/** The run page takes the steps one after another by itself. */
async function finishRun(page: Page): Promise<void> {
  await expect(page.getByTestId("loop-status").locator('[data-code="COMPLETED"]').first()).toBeVisible({ timeout: 180_000 });
}
