import { test, expect } from "@playwright/test";
import { env, live, pairBrowser, shot } from "./live-pairing";
import { openPage } from "./navigation";

// Unmocked: a real import of a long PDF (scripts/dogfood/knowledge_e2e.py) is cancelled by hand while PADOS reads it, and then imported again.
const NAME = /storage-plan/;
const READING_SECONDS = 25; // longer than the reading takes, so that a thread that went on would have stored the document by then

test("a running import is cancelled, adds nothing, and the same file can be imported again", async ({ page }) => {
  test.skip(!live, "needs scripts/dogfood/knowledge_e2e.py");
  test.setTimeout(420_000);
  await pairBrowser(page, "Playwright cancel");
  await openPage(page, "knowledge");
  const project = page.locator("select[name=knowledge-project]"), imports = page.getByTestId("knowledge-import");
  const document = page.getByTestId("knowledge-documents").getByRole("button", { name: NAME });
  const choose = async (): Promise<void> => {
    await project.selectOption({ label: env("PADOS_E2E_PROJECT_NAME") });
    await imports.locator("input[type=file]").setInputFiles(env("PADOS_E2E_LONG_FILE"));
    await imports.getByRole("button", { name: "匯入", exact: true }).click();
  };

  await choose();
  const running = imports.locator("li[data-status=RUNNING]").filter({ hasText: NAME });
  await expect(running).toBeVisible({ timeout: 30_000 });
  await shot(page, "cancel-01-running");
  await running.getByRole("button", { name: "取消", exact: true }).click();
  const row = imports.locator("li[data-status=CANCELLED]").filter({ hasText: NAME }); // in the folded list of what is over
  await expect(row).toContainText("已取消。沒有新增文件，上傳的副本已刪除。", { timeout: 20_000 });
  await page.waitForTimeout(READING_SECONDS * 1000);
  await page.reload();
  await project.selectOption({ label: env("PADOS_E2E_PROJECT_NAME") });
  await expect(row).toContainText("已取消。沒有新增文件", { timeout: 20_000 });
  await expect(page.getByTestId("knowledge-documents")).toBeVisible();
  await expect(document).toHaveCount(0);
  await imports.getByTestId("knowledge-jobs").locator("details > summary").click();
  await shot(page, "cancel-02-nothing-added");

  await choose();
  await expect(document).toHaveCount(1, { timeout: 240_000 });
  await expect(imports.locator("[data-status=RUNNING], [data-status=QUEUED]")).toHaveCount(0, { timeout: 240_000 });
  await shot(page, "cancel-03-imported-again");
});
