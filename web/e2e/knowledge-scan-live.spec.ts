import { test, expect } from "@playwright/test";
import { env, fitsPhone, live, pairBrowser, shot } from "./live-pairing";
import { openPage } from "./navigation";

// Unmocked: a scan of three pages, the second one empty (scripts/dogfood/knowledge_e2e.py), is read by a real Tesseract.
test("a scan is imported, and its import names the page without text", async ({ page }) => {
  test.skip(!live, "needs scripts/dogfood/knowledge_e2e.py with --tesseract");
  test.setTimeout(300_000);
  await pairBrowser(page, "Playwright scan");
  await openPage(page, "knowledge");
  await page.locator("select[name=knowledge-project]").selectOption({ label: env("PADOS_E2E_PROJECT_NAME") });
  const imports = page.getByTestId("knowledge-import");
  await imports.locator("input[type=file]").setInputFiles(env("PADOS_E2E_SCAN_FILE"));
  await imports.getByRole("button", { name: "匯入", exact: true }).click();

  const past = imports.getByTestId("knowledge-jobs").locator("details > summary");
  await expect(past).toContainText("其中有頁面找不到文字：1", { timeout: 180_000 }); // said while the list is still closed
  await past.click();
  const row = imports.locator("li[data-status=SUCCEEDED]").filter({ hasText: /seed-scan/ });
  await expect(row).toContainText("第 2 頁找不到文字");
  await expect(row).toContainText("文字由 OCR 辨識，可能有誤");
  await shot(page, "scan-01-import");
  await page.getByTestId("knowledge-documents").getByRole("button", { name: /seed-scan/ }).click();
  await expect(page.getByText("第 2 頁找不到文字").last()).toBeVisible();
  await fitsPhone(page);
  await shot(page, "scan-02-document-phone");
});
