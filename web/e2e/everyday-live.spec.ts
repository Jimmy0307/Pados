import { expect, test, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { join } from "node:path";
import { ALL_PAGES } from "../src/navigation";

// Unmocked: a real `pados serve`, its PostgreSQL and the Vite proxy; run by scripts/dogfood/everyday_e2e.py --playwright,
// which has filled two projects. One person walks from item to item and must never lose the place.
function env(name: string): string {
  const value = process.env[name];
  if (!value) throw new Error(`${name} is required for the live everyday spec`);
  return value;
}

function mintPairingCode(): string {
  const output = execFileSync(env("PADOS_E2E_PYTHON"), ["-m", "pados.cli.main", "device", "pair", "--json", "--base-url",
    env("PADOS_E2E_API_URL"), "--token-file", env("PADOS_E2E_TOKEN_FILE")], { encoding: "utf8", env: { ...process.env, PYTHONUTF8: "1" }, timeout: 60_000 });
  return String(JSON.parse(output.slice(output.indexOf("{"), output.lastIndexOf("}") + 1)).pairing_code);
}

const WIDE = { width: 1366, height: 768 }, PHONE = { width: 390, height: 844 };
const shot = (page: Page, name: string): Promise<Buffer> => page.screenshot({ path: join(env("PADOS_E2E_EVIDENCE_DIR"), `${name}.png`), fullPage: true });
const go = (page: Page, name: string): Promise<void> => page.getByRole("navigation", { name: "控制中心導覽" }).getByRole("button", { name, exact: true }).click();

/** Pages with a fixed width, and pages where Tab gets stuck or stops at something that cannot be seen. */
async function phoneAndKeyboard(page: Page): Promise<string[]> {
  const problems: string[] = [];
  await page.setViewportSize(PHONE);
  for (const id of ALL_PAGES) {
    await page.goto(`/operator.html#/${id}`);
    if (!await page.locator("#main h1, #main h2").first().waitFor({ timeout: 10_000 }).then(() => true, () => false)) problems.push(`${id}: no heading`);
    await page.waitForTimeout(400);
    const over = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    if (over > 0) problems.push(`${id}: ${over} px too wide`);
    await shot(page, `phone-${id}`);
    await page.locator("#main").focus();
    let before = "";
    for (let step = 0; step < 25; step += 1) {
      await page.keyboard.press("Tab");
      const now = await page.evaluate(() => {
        const at = document.activeElement;
        if (!at || at === document.body) return { key: "end", seen: true, name: "", parts: false };
        const box = at.getBoundingClientRect(), style = getComputedStyle(at);
        const index = [...document.querySelectorAll("*")].indexOf(at);
        return { key: String(index), seen: box.width > 0 && box.height > 0 && (style.outlineStyle !== "none" || style.boxShadow !== "none"), name: `${at.tagName}.${at.className}`,
          parts: at instanceof HTMLInputElement && ["date", "time"].includes(at.type) }; // Tab goes through year, month, day
      });
      if (now.key === "end") break;
      if (now.key === before && !now.parts) { problems.push(`${id}: Tab stays at ${now.name}`); break; }
      if (!now.seen) problems.push(`${id}: the focus is not visible at ${now.name}`);
      before = now.key;
    }
  }
  await page.setViewportSize(WIDE);
  return [...new Set(problems)];
}

test.use({ actionTimeout: 30_000, viewport: WIDE });
test("a day in the Control Center without a dead end", async ({ page, context }) => {
  test.skip(!process.env.PADOS_E2E_EVERYDAY_LIVE, "needs a live pados serve (see scripts/dogfood/everyday_e2e.py)");
  test.setTimeout(900_000);
  const project = env("PADOS_E2E_PROJECT_NAME"), other = env("PADOS_E2E_OTHER_PROJECT_NAME"), chat = env("PADOS_E2E_CHAT_ID");
  page.on("dialog", (dialog) => void dialog.accept());
  await page.goto("/operator.html");
  await page.getByRole("button", { name: "Control Center" }).click();
  await go(page, "今天");
  await page.locator("input[name=pairing-code]").fill(mintPairingCode());
  await page.locator("input[name=device-label]").fill("Playwright everyday");
  await page.getByRole("button", { name: "配對這個瀏覽器", exact: true }).click();

  await test.step("today: every project, collisions, an order that stays, a summary of facts", async () => {
    const rows = page.getByTestId("today-portfolio").locator("[data-project]");
    await expect(rows).toHaveCount(2, { timeout: 20_000 });
    await expect(page.getByTestId("today-conflicts").locator('[data-clash="day"]')).toContainText(other);
    await expect(page.getByTestId("today-summary")).toContainText("2 個進行中的專案");
    const last = await rows.nth(1).getAttribute("data-project");
    await rows.nth(1).locator('[data-by="-1"]').press("Enter");
    await expect(rows.first()).toHaveAttribute("data-project", last ?? "");
    await page.reload();
    await expect(rows.first()).toHaveAttribute("data-project", last ?? "", { timeout: 20_000 });
    await shot(page, "today");
  });

  await test.step("chat: the open conversation survives reload, back and a link", async () => {
    await go(page, "AI 對話");
    await page.locator("select[name=chat-project]").selectOption({ label: project });
    await page.getByRole("button", { name: "封面的討論" }).click();
    await expect(page).toHaveURL(new RegExp(`conversation=${chat}`));
    const open = page.getByRole("button", { name: "封面的討論" });
    await page.reload();
    await expect(open).toHaveAttribute("aria-current", "true");
    await page.getByRole("button", { name: "新對話" }).click();
    await expect(open).toHaveAttribute("aria-current", "false");
    await page.goBack();
    await expect(open).toHaveAttribute("aria-current", "true");
    const second = await context.newPage();
    await second.goto(page.url());
    await expect(second.getByRole("button", { name: "封面的討論" })).toHaveAttribute("aria-current", "true");
    await second.close();
  });

  await test.step("search: text in documents and memories, and each hit opens the item", async () => {
    await go(page, "搜尋");
    await page.locator("input[name=search-query]").fill("再生紙");
    await page.locator("input[name=search-query]").press("Enter");
    await expect(page.getByTestId("search-text-documents")).toContainText("內頁使用再生紙");
    await shot(page, "search");
    await page.locator("select[name=search-level]").selectOption("INTERNAL");
    await expect(page.getByTestId("search-withheld")).toContainText("1 份文件");
    await page.getByTestId("search-text-memories").getByRole("button", { name: "紙張" }).click();
    await expect(page.getByTestId("memory-detail")).toContainText("內頁一律使用再生紙");
    await page.reload();
    await expect(page.getByTestId("memory-detail")).toContainText("內頁一律使用再生紙");
    await page.goBack();
    await expect(page.locator("input[name=search-query]")).toHaveValue("再生紙");
    await page.getByTestId("search-text-documents").getByRole("button", { name: "印刷規格" }).click();
    await expect(page).toHaveURL(/#\/knowledge\?.*document=/);
    await expect(page.locator("#main")).toContainText("paper.md");
    await page.goBack();
    await page.getByTestId("search-tasks").getByRole("button", { name: "確認再生紙" }).click();
    await expect(page.getByTestId("task-editor")).toBeVisible();
  });

  await test.step("projects: progress, a goal opens, a registered project opens", async () => {
    await go(page, "專案 Projects");
    await expect(page.getByTestId("project-list").getByRole("progressbar")).toHaveCount(2);
    await page.getByRole("button", { name: `開啟 ${project}` }).click();
    await expect(page.getByTestId("project-progress")).toContainText("使用手冊沒有壞連結");
    await shot(page, "project");
    await page.getByTestId("project-progress").getByRole("button", { name: "使用手冊沒有壞連結" }).click();
    await expect(page.getByTestId("goal-plan")).toBeVisible();
    await page.goto("/operator.html#/projects");
    await page.getByRole("button", { name: `開啟 ${other}` }).click();
    await expect(page.getByTestId("project-name")).toHaveText(other);
  });

  await test.step("decisions: the proposal is answered on the memory page; the approval leads to the start", async () => {
    await go(page, "待我決定");
    await page.getByRole("button", { name: "到記憶頁面回答" }).click();
    await expect(page.getByTestId("memory-detail")).toContainText("雪銅紙");
    await page.goBack();
    await page.getByRole("button", { name: "核准", exact: true }).first().click();
    await expect(page.getByTestId("where-it-starts")).toContainText("目前還沒有執行");
    await shot(page, "approved");
    await page.getByRole("button", { name: "前往目標並開始" }).click();
    await page.getByRole("button", { name: "開始執行", exact: true }).click();
    await expect(page.getByTestId("plan-current")).toHaveAttribute("data-state", /RUNNING|FINISHED/);
  });

  await test.step("the failed run offers a new plan from what is left, which waits for its own approval", async () => {
    await expect(async () => {
      await page.goto("/operator.html#/recovery");
      await page.reload();
      await expect(page.getByTestId("recovery-item").first()).toBeVisible({ timeout: 5_000 });
    }).toPass({ timeout: 180_000 });
    await page.getByTestId("recovery-item").first().getByRole("button", { name: "取消執行" }).click();
    await expect(page.getByTestId("recovery-gone")).toBeVisible();
    await shot(page, "recovery");
    await page.getByTestId("recovery-gone").getByRole("button").click();
    await expect(page.getByTestId("replan")).toContainText("放進新計畫：1");
    await shot(page, "replan");
    await page.getByTestId("plan-preview").getByRole("button", { name: "用剩下的工作建立新計畫" }).click();
    await expect(page.getByTestId("plan-current")).toHaveAttribute("data-state", "WAITING_APPROVAL");
  });

  await test.step("work map: evidence opens, advice leads on, the list follows the arrow keys", async () => {
    await go(page, "工作心智圖 (Work Map)");
    await page.locator("select[name=map-project]").selectOption({ label: project });
    await page.getByRole("button", { name: "執行與紀錄" }).click();
    await page.getByRole("button", { name: "清單", exact: true }).click();
    await page.getByRole("button", { name: "全部展開" }).click();
    const rows = page.getByRole("treeitem");
    await rows.first().focus();
    await page.keyboard.press("ArrowDown");
    await expect(rows.nth(1)).toBeFocused();
    const count = await rows.count();
    await page.keyboard.press("ArrowLeft");
    await expect.poll(() => rows.count()).toBeLessThan(count);
    await page.keyboard.press("ArrowRight");
    await expect(rows).toHaveCount(count);
    const evidence = page.locator('[data-node-id^="evidence:"][data-node-id*="stdout"]').first();
    await evidence.locator(".map-row-main").click();
    await shot(page, "work-map");
    await page.getByTestId("work-map-detail").getByRole("button", { name: /檢視/ }).click();
    await expect(page.getByRole("dialog")).toContainText("SHA-256");
    await page.keyboard.press("Escape");
    await page.locator('[data-node-id^="decision:approval:"]').filter({ has: page.locator('[data-code="PENDING"]') }).first().locator(".map-row-main").click();
    await page.getByTestId("map-next-open").click();
    await expect(page).toHaveURL(/#\/approvals\?approval=/);
    await expect(page.locator(".control-review")).toBeVisible();
  });

  await test.step("one place for a new request; its approval leads to the start", async () => {
    await page.goto("/operator.html#/work");
    await expect(page).toHaveURL(/#\/workloop/);
    await page.locator("select[name=project]").selectOption({ label: other });
    await page.getByLabel("標題").fill("檢查印刷文件");
    await page.locator("select[name=work-kind]").selectOption("CHECK_LINKS");
    await page.getByLabel("要做什麼").fill("檢查文件連結。");
    await page.getByRole("button", { name: "產生計畫", exact: true }).click();
    await expect(page.getByTestId("work-plan")).toContainText("檢查印刷文件");
    await page.goto("/operator.html#/approvals");
    await page.getByRole("row").filter({ hasText: other }).getByRole("button", { name: "檢視" }).click();
    await page.locator(".control-review").getByRole("button", { name: "核准", exact: true }).click();
    await page.getByRole("button", { name: "前往需求並開始" }).click();
    await expect(page.getByRole("button", { name: "開始執行", exact: true })).toBeVisible();
    await shot(page, "request-start");
  });

  await test.step("every page at 390 pixels and with the keyboard", async () => {
    expect(await phoneAndKeyboard(page)).toEqual([]);
  });
});
