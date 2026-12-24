import { test, expect, type Locator, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { join } from "node:path";

// Unmocked: a real `pados serve`, its PostgreSQL and a real folder, prepared by scripts/dogfood/library_e2e.py, which also
// changes the folder between the two phases and checks the database after them.
const phase = process.env.PADOS_E2E_LIBRARY_PHASE ?? "";
const PLACE = "在原始檔案中開啟這個位置";

function env(name: string): string {
  const value = process.env[name];
  if (!value) throw new Error(`${name} is required for the live library spec`);
  return value;
}

function operatorValue(): string {
  return readFileSync(env("PADOS_E2E_TOKEN_FILE"), "utf8").trim();
}

async function shot(page: Page, name: string, top?: Locator): Promise<void> {
  await top?.evaluate((element) => element.scrollIntoView({ block: "start" }));
  await page.screenshot({ path: join(env("PADOS_E2E_EVIDENCE_DIR"), `${name}.png`) });
}

function mintPairingCode(): string {
  const output = execFileSync(env("PADOS_E2E_PYTHON"), ["-m", "pados.cli.main", "device", "pair", "--json", "--base-url",
    env("PADOS_E2E_API_URL"), "--token-file", env("PADOS_E2E_TOKEN_FILE")], { encoding: "utf8", env: { ...process.env, PYTHONUTF8: "1" }, timeout: 60_000 });
  return String(JSON.parse(output.slice(output.indexOf("{"), output.lastIndexOf("}") + 1)).pairing_code);
}

/** Pair on the Knowledge page. A cold Vite proxy may reload once, so the attempt is repeated a bounded number of times. */
async function openKnowledge(page: Page): Promise<void> {
  const chooser = page.locator("select[name=knowledge-project]");
  for (let attempt = 1; attempt <= 3 && !await chooser.isVisible(); attempt += 1) {
    await page.goto("/operator.html#/knowledge");
    await page.waitForLoadState("networkidle");
    if (await chooser.isVisible()) break;
    await page.locator("input[name=pairing-code]").fill(mintPairingCode());
    await page.locator("input[name=device-label]").fill("Playwright library");
    await page.getByRole("button", { name: "配對這個瀏覽器", exact: true }).click();
    await chooser.waitFor({ timeout: 20_000 }).catch(() => undefined);
  }
  await chooser.selectOption({ label: env("PADOS_E2E_PROJECT_NAME") });
}

async function confirmed(form: Locator): Promise<void> {
  await form.locator("input[type=password]").fill(operatorValue());
  await form.getByRole("button").click();
}

async function chooseFolder(page: Page): Promise<Locator> {
  await page.getByTestId("folder-import").locator("input[type=file]").setInputFiles(env("PADOS_E2E_FOLDER"));
  const plan = page.getByTestId("folder-plan");
  await expect(plan).toBeVisible({ timeout: 120_000 });
  return plan;
}

test("first: keep originals, import a folder, lose the connection, go on", async ({ page, context }) => {
  test.skip(phase !== "first", "started by scripts/dogfood/library_e2e.py");
  test.setTimeout(2_400_000);
  await openKnowledge(page);
  const originals = page.getByTestId("originals");
  await originals.locator("summary").first().click();
  await confirmed(originals.getByRole("form", { name: "從現在起保留原始檔案" }));
  await expect(originals.getByText("原始檔案：新匯入的會保留")).toBeVisible();

  const plan = await chooseFolder(page);
  await expect(plan).toContainText("新增：210");
  await expect(plan).toContainText("不接受：2");
  await expect(plan).toContainText("略過的隱藏檔案：1");
  await shot(page, "01-first-comparison", plan);
  await plan.getByRole("button", { name: "匯入 210 個檔案" }).click();
  await expect(plan).toContainText(/已匯入 [1-9]\d \/ 210/, { timeout: 600_000 });
  await context.setOffline(true);
  const again = plan.getByRole("button", { name: /^繼續匯入 \d+ 個檔案$/ });
  await expect(again).toBeVisible({ timeout: 120_000 });
  await shot(page, "02-connection-lost", plan);
  await context.setOffline(false);
  await again.click();
  await expect(plan).toContainText("已匯入 210 個檔案。", { timeout: 1_800_000 });
  await shot(page, "03-first-import-done", plan);
});

test("second: only the changes, the place of a quotation, old versions, an old document, memories", async ({ page }) => {
  test.skip(phase !== "second", "started by scripts/dogfood/library_e2e.py");
  test.setTimeout(900_000);
  await openKnowledge(page);
  const plan = await chooseFolder(page);
  for (const line of ["已知的資料夾：Papers", "新增：5", "已不在資料夾中：3"]) await expect(plan).toContainText(line);
  await expect(plan.locator("[data-state=CHANGED] li")).toHaveCount(13);
  await expect(plan.locator("[data-state=KNOWN] li")).toHaveText(/archive\/note-150\.md/);
  await shot(page, "04-second-comparison", plan);
  await plan.getByRole("button", { name: "匯入 18 個檔案" }).click();
  await expect(plan).toContainText("已匯入 18 個檔案。", { timeout: 600_000 });

  await page.getByLabel("想找什麼？").fill("heronpage3 finding");
  await page.keyboard.press("Enter");
  const hit = page.getByTestId("knowledge-hit").filter({ hasText: "heronpage3" }).first();
  await hit.getByRole("button", { name: "開啟證據" }).click();
  await page.getByRole("button", { name: PLACE }).first().click();
  const viewer = page.getByTestId("file-viewer");
  await expect(viewer.locator("canvas").first()).toBeVisible({ timeout: 60_000 });
  await expect(viewer.locator(".pdf-mark").first()).toBeVisible({ timeout: 30_000 });
  await shot(page, "05-quotation-in-the-kept-pdf");
  await page.getByRole("dialog").getByRole("button", { name: "關閉" }).click();

  const versions = page.getByTestId("old-versions");
  await versions.locator("summary").first().click();
  await versions.locator("input[type=number]").nth(0).fill("1");
  await versions.locator("input[type=number]").nth(1).fill("0");
  await versions.getByRole("button", { name: "顯示會移除的版本" }).click();
  await expect(versions.getByTestId("old-versions-preview")).toContainText("將移除 12 個舊版本", { timeout: 90_000 });
  await expect(versions).toContainText("因為有內容引用而留著的舊版本：1");
  await versions.getByTestId("old-versions-preview").scrollIntoViewIfNeeded();
  await shot(page, "06-old-versions");
  await confirmed(versions.getByRole("form", { name: "移除 12 個舊版本" }));
  await expect(versions).toContainText("已移除 12 個舊版本。", { timeout: 90_000 });

  const unlinked = page.getByTestId("unlinked");
  await unlinked.locator("summary").first().click();
  await confirmed(unlinked.getByRole("form", { name: "顯示這些文件" }));
  await expect(unlinked).toContainText("early");
  await confirmed(unlinked.getByRole("form", { name: "加入這個專案" }));
  await expect(unlinked).toContainText("已加入這個專案");
  await page.getByLabel("想找什麼？").fill("badgerearly");
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("knowledge-hit").filter({ hasText: "badgerearly" })).toBeVisible({ timeout: 60_000 });

  await page.goto("/operator.html#/memory");
  const list = page.getByTestId("memory-list");
  await page.locator("select").filter({ hasText: env("PADOS_E2E_PROJECT_NAME") }).first().selectOption({ label: env("PADOS_E2E_PROJECT_NAME") });
  await expect(list).toContainText("Backups");
  const state = page.getByTestId("memory-search-state");
  await list.locator("input[name=memory-search]").fill("storage schedule");
  await list.getByRole("button", { name: "搜尋" }).first().click();
  if (process.env.PADOS_E2E_MEANING === "1") {
    // Nobody presses a button: the server lets the model read the memories. The words alone would find nothing.
    await expect(async () => {
      await list.getByRole("button", { name: "搜尋" }).first().click();
      await expect(state).toContainText("模型已讀取 3 / 3", { timeout: 2_000 });
    }).toPass({ timeout: 120_000 });
    await expect(list.getByTestId("memory").first()).toContainText("Backups");
  } else {
    await expect(state).toContainText("目前只依文字搜尋記憶。");
  }
  await list.scrollIntoViewIfNeeded();
  await shot(page, "07-memory-search");
});
