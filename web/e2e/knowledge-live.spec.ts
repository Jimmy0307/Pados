import { test, expect, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { join } from "node:path";

// Unmocked: a real `pados serve` and its PostgreSQL, started by scripts/dogfood/knowledge_e2e.py. The main path of a
// person: pair the browser, choose the project, import two files, edit details, search, open the evidence, connect the two documents
// with that evidence, add a version, and remove a document after its preview
// with the control token, because a paired browser alone may not remove anything.
const live = process.env.PADOS_E2E_KNOWLEDGE_LIVE === "1";

function env(name: string): string {
  const value = process.env[name];
  if (!value) throw new Error(`${name} is required for the live knowledge spec`);
  return value;
}

async function shot(page: Page, name: string): Promise<void> {
  await page.screenshot({ path: join(env("PADOS_E2E_EVIDENCE_DIR"), `${name}.png`), fullPage: true });
}

function mintPairingCode(): string {
  const output = execFileSync(env("PADOS_E2E_PYTHON"), ["-m", "pados.cli.main", "device", "pair", "--json", "--base-url",
    env("PADOS_E2E_API_URL"), "--token-file", env("PADOS_E2E_TOKEN_FILE")], { encoding: "utf8", env: { ...process.env, PYTHONUTF8: "1" }, timeout: 60_000 });
  return String(JSON.parse(output.slice(output.indexOf("{"), output.lastIndexOf("}") + 1)).pairing_code);
}

/** Open the page and pair through it. A cold Vite proxy may reload once, so the attempt is repeated a bounded number of times. */
async function openPaired(page: Page, label: string): Promise<void> {
  const paired = page.getByText(`已配對為 ${label}（裝置 dev_`).first();
  for (let attempt = 1; attempt <= 3; attempt += 1) {
    await page.goto("/operator.html");
    await page.getByRole("button", { name: "Control Center" }).click();
    await page.getByRole("navigation", { name: "控制中心導覽" }).getByRole("button", { name: "知識庫 (Knowledge)" }).click();
    await page.waitForLoadState("networkidle");
    if (await paired.isVisible()) return;
    await page.locator("input[name=pairing-code]").fill(mintPairingCode());
    await page.locator("input[name=device-label]").fill(label);
    await page.getByRole("button", { name: "配對這個瀏覽器", exact: true }).click();
    try {
      await expect(paired).toBeVisible({ timeout: 20_000 });
      return;
    } catch (error) {
      if (attempt === 3) throw error;
    }
  }
}

test.describe("live project knowledge", () => {
  test.skip(!live, "set PADOS_E2E_KNOWLEDGE_LIVE=1 with a live pados serve (see scripts/dogfood/knowledge_e2e.py)");

  test("import, search, evidence, relationship, version and removal", async ({ page }) => {
    test.setTimeout(240_000);
    await openPaired(page, "Playwright knowledge");
    await page.locator("select[name=knowledge-project]").selectOption({ label: env("PADOS_E2E_PROJECT_NAME") });

    const imports = page.getByTestId("knowledge-import");
    await imports.locator("input[type=file]").setInputFiles([
      { name: "計畫.md", mimeType: "text/markdown", buffer: Buffer.from("# 種子計畫\n\n## 方法\n\n本研究比較三種種子保存方法。\n") },
      { name: "結果.csv", mimeType: "text/csv", buffer: Buffer.from("方法,發芽率\n低溫保存,91\n常溫保存,62\n") }]);
    await imports.getByRole("button", { name: "匯入", exact: true }).click();
    const documents = page.getByTestId("knowledge-documents");
    await expect(documents.getByRole("button", { name: /種子計畫/ })).toBeVisible({ timeout: 60_000 });
    await expect(documents.getByRole("button", { name: /結果/ })).toBeVisible({ timeout: 60_000 });
    await expect(imports.locator("[data-status=RUNNING], [data-status=QUEUED]")).toHaveCount(0, { timeout: 60_000 });
    await shot(page, "01-imported");

    const search = page.getByTestId("knowledge-search");
    await search.getByLabel("想找什麼？").fill("種子保存方法");
    await search.getByRole("button", { name: "搜尋文件" }).click();
    const hit = search.getByTestId("knowledge-hit").filter({ hasText: "本研究比較三種種子保存方法" });
    await hit.getByRole("button", { name: "開啟證據" }).click();
    await expect(hit.getByTestId("knowledge-evidence").locator("mark")).toContainText("本研究比較三種種子保存方法");
    await expect(hit.getByTestId("knowledge-evidence")).toContainText("計畫.md · L");
    await hit.getByRole("button", { name: "用於建立關係" }).click();
    await shot(page, "02-evidence");

    const relationships = page.getByTestId("knowledge-relationships");
    await relationships.getByText("新增關係").click();
    const form = relationships.getByRole("form", { name: "新增關係" });
    await form.locator("select").nth(0).selectOption({ label: "結果" });
    await form.locator("select").nth(1).selectOption("SUPPORTS");
    await form.locator("select").nth(2).selectOption({ label: "種子計畫" });
    await expect(form.getByText("在上方搜尋中選用的證據：1 筆")).toBeVisible();
    await form.getByRole("button", { name: "儲存關係" }).click();
    const relationship = relationships.getByTestId("knowledge-relationship").filter({ hasText: "支持" });
    await expect(relationship).toContainText("已由人員確認");
    await relationship.getByRole("button", { name: "證據 1" }).click();
    await expect(relationship.getByTestId("knowledge-evidence")).toBeVisible();

    await documents.getByRole("button", { name: /種子計畫/ }).click();
    await documents.getByText("加入新版本").click();
    await documents.locator("input[type=file]").setInputFiles({ name: "計畫-2.md", mimeType: "text/markdown", buffer: Buffer.from("# 種子計畫\n\n改為比較四種方法。\n") });
    await documents.getByRole("button", { name: "匯入為新版本" }).click();
    await expect(documents.getByTestId("knowledge-version")).toHaveCount(2, { timeout: 60_000 });
    await expect(imports.locator("[data-status=RUNNING], [data-status=QUEUED]")).toHaveCount(0, { timeout: 60_000 });
    const details = documents.getByRole("form", { name: "在這個專案中的資料" });
    await details.getByLabel("標題").fill("我的計畫");
    await details.getByLabel("標籤，以逗號分隔").fill("種子, 保存");
    await details.getByRole("button", { name: "儲存資料" }).click();
    await expect(documents.getByRole("button", { name: /我的計畫/ })).toBeVisible();
    await shot(page, "03-versions-and-details");

    await documents.getByRole("button", { name: "從這個專案移除…" }).click();
    await expect(documents.getByTestId("removal-preview")).toContainText("2 個版本");
    await shot(page, "04-removal-preview");
    const remove = documents.getByRole("form", { name: "移除文件" });
    await expect(remove.getByRole("button", { name: "移除文件" })).toBeDisabled();
    await remove.locator("input[type=password]").fill(readFileSync(env("PADOS_E2E_TOKEN_FILE"), "utf8").trim());
    await remove.getByRole("button", { name: "移除文件" }).click();
    await expect(documents.getByRole("button", { name: /我的計畫/ })).toHaveCount(0);
    await expect(relationships.getByTestId("knowledge-relationship").filter({ hasText: "支持" })).toHaveCount(0);

    await page.setViewportSize({ width: 390, height: 844 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    await shot(page, "05-phone");
  });
});
