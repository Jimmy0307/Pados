import { expect, test, type Page } from "@playwright/test";
import { mockShell, projectId } from "./shell-fixture";

// Mocked API: the file viewer. A file is shown by its type, its content never becomes HTML, a PDF is only drawn, and the
// keyboard goes in, stays in and comes back.
const batchId = "22222222-2222-4222-8222-222222222222";
const sha = "b".repeat(64);
const PNG = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==", "base64");

/** Two pages; the first opens a web address and runs a script when a reader obeys it. */
function pdf(): Buffer {
  const text = (words: string): string => { const body = `BT /F1 24 Tf 40 100 Td (${words}) Tj ET`; return `<< /Length ${body.length} >>\nstream\n${body}\nendstream`; };
  const pageOf = (content: number): string => `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents ${content} 0 R /Resources << /Font << /F1 7 0 R >> >> `
    + "/Annots [<< /Type /Annot /Subtype /Link /Rect [0 0 300 200] /A << /S /URI /URI (https://outside.example/) >> >>] >>";
  const objects = ["<< /Type /Catalog /Pages 2 0 R /OpenAction << /S /JavaScript /JS (app.alert\\('x'\\)) >> >>", "<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>",
    pageOf(5), pageOf(6), text("First page"), text("Second page"), "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"];
  let out = "%PDF-1.4\n";
  const at = objects.map((object, index) => { const start = out.length; out += `${index + 1} 0 obj\n${object}\nendobj\n`; return start; });
  const xref = out.length;
  out += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n${at.map((start) => `${String(start).padStart(10, "0")} 00000 n \n`).join("")}`;
  return Buffer.from(`${out}trailer << /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF`, "latin1");
}

async function open(page: Page, contentType: string, body: Buffer | string, status = 200): Promise<{ outside: string[]; dialogs: string[] }> {
  const outside: string[] = [];
  const dialogs: string[] = [];
  page.on("request", (request) => { if (!/^(blob|data):|^http:\/\/127\.0\.0\.1:/.test(request.url())) outside.push(request.url()); });
  page.on("dialog", (dialog) => { dialogs.push(dialog.message()); void dialog.dismiss(); });
  await mockShell(page);
  const batch = { batch_id: batchId, project_id: projectId, status: "STAGED", files: [{ filename: "paper.pdf", relative_path: "paper.pdf", sha256: sha, file_size: 3, mime_type: "application/pdf", duplicate_status: "UNKNOWN" }] };
  await page.route("**/api/projects", (route) => route.fulfill({ json: { projects: [{ id: projectId, name: "Synthetic" }] } }));
  await page.route(`**/api/projects/${projectId}/corpus/batches*`, (route) => route.fulfill({ json: { batches: [batch] } }));
  await page.route(`**/api/corpus/batches/${batchId}?*`, (route) => route.fulfill({ json: { status: "ok", batch, manifest_sha256: sha, authorization_present: false } }));
  await page.route(`**/api/corpus/batches/${batchId}/file?*`, (route) => (status === 200
    ? route.fulfill({ status, contentType, body, headers: { "X-PADOS-SHA256": sha, "Content-Disposition": 'attachment; filename="paper.file"' } })
    : route.fulfill({ status, json: { detail: { code: "STAGING_TREE_CHANGED", message: "changed" } } })));
  await page.goto("/operator.html#/corpus");
  await page.getByRole("button", { name: "檢視", exact: true }).first().click();
  await page.getByRole("button", { name: "檢視 paper.pdf" }).click();
  await expect(page.getByTestId("file-viewer")).toBeVisible();
  return { outside, dialogs };
}

const dark = (page: Page): Promise<number> => page.getByTestId("pdf-canvas").evaluate((canvas) => {
  const element = canvas as HTMLCanvasElement;
  const pixels = element.getContext("2d")?.getImageData(0, 0, element.width, element.height).data ?? [];
  let count = 0;
  for (let at = 0; at < pixels.length; at += 4) if (pixels[at] < 100) count += 1;
  return count;
});

test("a PDF is drawn page by page; its link and script do nothing and nothing is asked from elsewhere", async ({ page }) => {
  const seen = await open(page, "application/pdf", pdf());
  const viewer = page.getByTestId("file-viewer");
  await expect(viewer.getByText("第 1 頁，共 2 頁").first()).toBeVisible();
  await expect(page.getByTestId("pdf-canvas")).toHaveAttribute("data-drawn", "1");
  expect(await dark(page)).toBeGreaterThan(50);  // the words are there
  await viewer.getByRole("button", { name: "下一頁" }).click();
  await expect(page.getByTestId("pdf-canvas")).toHaveAttribute("data-drawn", "2");
  await expect(viewer.locator("a[href^=http], iframe, embed, object")).toHaveCount(0);
  await expect(viewer.getByText(sha)).toBeVisible();
  expect(seen).toEqual({ outside: [], dialogs: [] });
});

test("a damaged PDF and a refused file say so", async ({ page }) => {
  await open(page, "application/pdf", "not a pdf");
  await expect(page.getByTestId("file-viewer").getByRole("alert")).toContainText("無法顯示這個 PDF");
});

test("a refusal shows no file and offers no download", async ({ page }) => {
  await open(page, "", "", 409);
  const viewer = page.getByTestId("file-viewer");
  await expect(viewer.locator('[data-code="STAGING_TREE_CHANGED"]').first()).toBeVisible();
  await expect(viewer.getByRole("link", { name: "下載" })).toHaveCount(0);
});

test("a table, JSON and Markdown are shown as text, never as HTML", async ({ page }) => {
  const seen = await open(page, "text/csv; charset=utf-8", 'name,note\n"<img src=x onerror=alert(1)>","a,b"\n');
  const viewer = page.getByTestId("file-viewer");
  await expect(viewer.getByRole("columnheader", { name: "name" })).toBeVisible();
  await expect(viewer.getByRole("cell", { name: "<img src=x onerror=alert(1)>" })).toBeVisible();
  await expect(viewer.getByRole("cell", { name: "a,b" })).toBeVisible();
  await expect(viewer.locator("img")).toHaveCount(0);
  expect(seen.dialogs).toEqual([]);
});

test("Markdown does not run or load what is written in it", async ({ page }) => {
  const seen = await open(page, "text/markdown", "# Title\n\n<script>alert(1)</script>\n\n![x](https://outside.example/x.png)\n");
  const viewer = page.getByTestId("file-viewer");
  await expect(viewer.getByRole("heading", { name: "Title" })).toBeVisible();
  await expect(viewer.getByText("<script>alert(1)</script>")).toBeVisible();
  await expect(viewer.locator("img, script")).toHaveCount(0);
  expect(seen).toEqual({ outside: [], dialogs: [] });
});

test("an image is shown; any other type is only a download with its name", async ({ page }) => {
  await open(page, "image/png", PNG);
  await expect(page.getByTestId("file-viewer").getByRole("img", { name: "paper.file" })).toBeVisible();
});

test("a type that is not shown can be downloaded under its name", async ({ page }) => {
  await open(page, "application/octet-stream", "<script>alert(1)</script>");
  const viewer = page.getByTestId("file-viewer");
  await expect(viewer.getByText("這裡不顯示這類檔案")).toBeVisible();
  const download = page.waitForEvent("download");
  await viewer.getByRole("link", { name: "下載" }).click();
  expect((await download).suggestedFilename()).toBe("paper.file");
});

test("the keyboard goes into the viewer, stays there, and Escape brings it back to the button", async ({ page }) => {
  await open(page, "text/plain", "words");
  const viewer = page.getByTestId("file-viewer");
  await expect(viewer.getByText("words")).toBeVisible();
  await expect(viewer.getByRole("button", { name: "關閉" })).toBeFocused();
  for (let press = 0; press < 5; press += 1) {
    await page.keyboard.press("Tab");
    expect(await viewer.evaluate((element) => element.contains(document.activeElement))).toBe(true);
  }
  await page.keyboard.press("Escape");
  await expect(viewer).toHaveCount(0);
  await expect(page.getByRole("button", { name: "檢視 paper.pdf" })).toBeFocused();
});
