import { mkdirSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { test, expect, type Page, type Request, type TestInfo } from "@playwright/test";

// Mocked API: keeping a collection. A folder is compared first and then imported file by file, also after the server went
// away; an original opens at its quotation; what deletes needs its preview and the control token; the old page leads here.
// The real API, database and browser are covered by scripts/dogfood/library_e2e.py.
const project = "325f8168-efec-4818-99ac-b00a03d6accd";
const base = `/control/projects/${project}/knowledge`;
const doc = "aaaaaaaa-0000-4000-8000-000000000001";
const at = "2026-12-23T08:00:00+00:00";
const old = "cccccccc-0000-4000-8000-000000000001";
const text = "# 筆記\r\n\r\n本研究會  比較三種方法。\r\n";
const status = {
  state: "READY", reason: "CURRENT", next_step: null, command: null, project_classification: "INTERNAL",
  embedding: { model: "m", state: "ENGINE_NOT_INSTALLED", index: null, component: null },
  ocr: { engine: "tesseract", state: "OCR_ENGINE_NOT_INSTALLED", live_validation: "NOT_LIVE_VALIDATED" },
  malware_scanner: "NOT_CONFIGURED", reranker: { mode: "SHADOW", applied: false },
  formats: [{ label: "Markdown", extensions: [".md"], max_bytes: 10485760, needs_ocr: false }],
};
const version = { id: "v1", ordinal: 1, file_name: "plan.md", format: "Markdown", size_bytes: 120, content_hash: "a".repeat(64), parser_version: "p", text_status: "READY", units: 1, chunks: 1,
  embedded_chunks: 0, warnings: [], malware_scan: "NOT_CONFIGURED", imported_by: "operator:control-token", imported_at: at, original_kept: true };
const documentOf = (world: World) => ({ id: doc, title: "研究計畫", original_title: "研究計畫", title_override: null, tags: [], notes: "", classification: "INTERNAL", status: "ACTIVE", review_on: world.review,
  created_by: "p", created_at: at, updated_by: "p", updated_at: at, version_count: 1, latest_version: version, versions: [version] });
const hit = { evidence_id: "e1", document_id: doc, title: "研究計畫", classification: "INTERNAL", version: 1, file_name: "plan.md", unit: 1, section: null, anchor_label: "L3", quote: "本研究會 比較三種方法", score: 1, keyword_score: 1, similarity: null };
const oldVersion = { document_id: doc, title: "研究計畫", version: 1, file_name: "plan.md", imported_at: at, size_bytes: 9 };

type World = { review: string | null; keep: boolean; linked: boolean; stored: Set<string>; refuse: string | null; changed: string | null; writes: Request[] };
type Answer = { status?: number; json?: object; body?: string; headers?: Record<string, string> };

function planned(world: World, body: { files: { path: string }[] }): object {
  const files = body.files.map(({ path }) => ({ path, state: path.endsWith(".exe") ? "REFUSED" : path === world.changed ? "CHANGED" : world.stored.has(path) ? "UNCHANGED" : "NEW", same_as: null, document_id: path === world.changed ? doc : null, removed_before: false, classification: path === world.changed ? "INTERNAL" : null,
    code: path.endsWith(".exe") ? "KNOWLEDGE_FORMAT_UNSUPPORTED" : null }));
  const counts = Object.fromEntries(["NEW", "CHANGED", "UNCHANGED", "OLDER", "KNOWN", "COPY", "REFUSED"].map((state) => [state, files.filter((item) => item.state === state).length]));
  return { plan: { folder: "Notes", known_folder: world.stored.size > 0, files, counts, gone: world.stored.size ? [{ path: "left.md", document_id: doc }] : [] } };
}

function answer(world: World, url: URL, request: Request): Answer {
  const path = url.pathname.slice(base.length);
  const read = request.method() === "GET";
  if (path === "") return { json: { knowledge: status } };
  if (path === "/documents") return { json: { documents: url.searchParams.get("title") === "nothing" ? [] : [documentOf(world)], total: 1, limit: 50, offset: 0 } };
  if (path === `/documents/${doc}`) return { json: { document: documentOf(world) } };
  if (path === `/documents/${doc}/review`) { world.review = (request.postDataJSON() as { review_on: string | null }).review_on; return { json: { document: documentOf(world) } }; }
  if (path === `/documents/${doc}/versions/1/original`) return { body: text, headers: { "Content-Type": "text/markdown", "Content-Disposition": 'attachment; filename="plan.md"', "X-PADOS-SHA256": "a".repeat(64) } };
  if (path === `/documents/${doc}/classification`) return { json: { document: documentOf(world) } };
  if (path === "/folder/plan") return { json: planned(world, request.postDataJSON() as { files: { path: string }[] }) };
  if (path === "/imports") {
    const name = url.searchParams.get("folder_path") ?? "";
    if (name === world.refuse) return { status: 503, json: { error: { code: "KNOWLEDGE_UNAVAILABLE", retryable: true, write_occurred: "NO" } } };
    world.stored.add(name);
    return { status: 202, json: { job: { id: name, status: "QUEUED", warnings: [], progress: { done: 0, total: 0 } } } };
  }
  if (path.startsWith("/jobs/")) return { json: { job: { id: "x", status: "SUCCEEDED", error_code: null, warnings: [], progress: { done: 0, total: 0 } } } };
  if (path === "/jobs") return { json: { jobs: [] } };
  if (path === "/originals") { if (!read) world.keep = true; return { json: { originals: { keep: world.keep, files: 2, bytes: 2048, limit_bytes: 2147483648, changed_by: null, changed_at: null } } }; }
  if (path === "/search") return { json: { query: "x", mode: "KEYWORD", semantic_unavailable: "ENGINE_NOT_INSTALLED", ceiling: "RESTRICTED", withheld_documents: 0, candidates_truncated: false, results: [hit] } };
  if (path === "/evidence/e1") return { json: { evidence: { ...hit, id: "e1", is_latest_version: true, content_hash: "a".repeat(64), start: 0, end: 12, text: "本研究會 比較三種方法。", original_kept: true, anchor: { kind: "lines" } } } };
  if (path === "/versions/cleanup") return read ? { json: { preview: { keep: 3, older_than_days: 180, removes: [oldVersion], kept_named: [{ ...oldVersion, title: "引用中" }], kept_named_count: 1, more: false, confirmation: "c".repeat(64) } } } : { json: { removed: { versions: 1, documents: 1 } } };
  if (path === `/unlinked/${old}/link`) { world.linked = true; return { json: { document_id: doc } }; }
  if (path === "/relationships") return { json: { relationships: [] } };
  return { status: 404, json: { error: { code: "KNOWLEDGE_NOT_FOUND", retryable: false, write_occurred: "NO" } } };
}

const paired = { enabled: true, authenticated: true, device_id: "dev_0123456789abcdef", device_label: "Test browser", auth_method: "device_pairing",
  expires_at: "2027-12-24T10:00:00Z", idle_expires_at: "2027-12-23T12:00:00Z", csrf_token: "synthetic-csrf-value", providers: [] };

async function open(page: Page, value: Partial<World> = {}, session = false): Promise<World> {
  const world: World = { review: null, keep: false, linked: false, stored: new Set(), refuse: null, changed: null, writes: [], ...value };
  await page.route("**/api/**", (route) => route.fulfill({ json: {} }));
  await page.route(/\/api\/projects\?/, (route) => route.fulfill({ json: { projects: [{ id: project, name: "示範專案" }], pagination: { total: 1 } } }));
  await page.route("**/control/knowledge/unlinked", (route) => route.fulfill({ json: { total: world.linked ? 0 : 1, documents: world.linked ? [] : [{ id: old, title: "舊文件", file_name: "old.pdf", versions: 1, pages: 3, stored_at: at, recorded_project_id: null }] } }));
  await page.route((url) => url.pathname.startsWith(base), (route) => {
    const request = route.request();
    if (request.method() === "POST") world.writes.push(request);
    return route.fulfill(answer(world, new URL(request.url()), request));
  });
  if (session) await page.route("**/identity/v1/session", (route) => route.fulfill({ json: paired }));
  await page.goto("/operator.html#/knowledge");
  if (!session) {
    await page.locator("input[name=control-token]").fill("synthetic-control-value");
    await page.getByRole("button", { name: "使用 token" }).click();
  }
  await page.locator("select[name=knowledge-project]").selectOption(project);
  return world;
}

function folder(info: TestInfo): string {
  const root = join(info.outputPath("folder"), "Notes");
  rmSync(root, { recursive: true, force: true });
  mkdirSync(join(root, "sub"), { recursive: true });
  mkdirSync(join(root, ".git"));
  for (const name of ["a.md", "b.md", "sub/c.md", "tool.exe", ".git/config"]) writeFileSync(join(root, name), `text of ${name}`);
  return root;
}

const fits = (page: Page): Promise<boolean> => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
const sentPaths = (world: World): (string | null)[] => world.writes.filter((item) => item.url().includes("/imports")).map((item) => new URL(item.url()).searchParams.get("folder_path")).sort();

test("a folder is compared first, imported file by file, and goes on after an interruption", async ({ page }, info) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const world = await open(page, { refuse: "sub/c.md" });
  const section = page.getByTestId("folder-import");
  await section.locator("input[type=file]").setInputFiles(folder(info));
  const plan = page.getByTestId("folder-plan");
  await expect(plan).toContainText("新的資料夾：Notes");
  await expect(plan).toContainText("新增：3");
  await expect(plan).toContainText("略過的隱藏檔案：1");
  await expect(plan.locator("[data-state=REFUSED]")).toContainText("不接受這種檔案類型。");
  expect(sentPaths(world)).toEqual([]);
  expect(await fits(page)).toBe(true);
  await plan.getByRole("button", { name: "匯入 3 個檔案" }).click();
  await expect(plan.getByRole("button", { name: "繼續匯入 1 個檔案" })).toBeVisible();
  await expect(plan).toContainText("已匯入 2 / 3。");
  world.refuse = null;
  await plan.getByRole("button", { name: "繼續匯入 1 個檔案" }).click();
  await expect(plan).toContainText("已匯入 3 個檔案。");
  expect(sentPaths(world)).toEqual(["a.md", "b.md", "sub/c.md", "sub/c.md"]);
  await section.locator("input[type=file]").setInputFiles(folder(info));
  await expect(plan).toContainText("已知的資料夾：Notes");
  await expect(plan).toContainText("不需要匯入");
  await expect(plan).toContainText("已不在資料夾中：1");
});

for (const [choice, level, raised] of [["把這些文件提高到「RESTRICTED」（包含所有版本）", "RESTRICTED", 1], ["保留這些文件的等級", "INTERNAL", 0]] as const) {
  test(`a stricter level for a changed file is asked about: ${level}`, async ({ page }, info) => {
    await page.setViewportSize({ width: 390, height: 844 });
    const world = await open(page, { changed: "a.md" });
    await page.getByTestId("folder-import").locator("input[type=file]").setInputFiles(folder(info));
    const plan = page.getByTestId("folder-plan");
    const start = plan.getByRole("button", { name: "匯入 3 個檔案" });
    await expect(start).toBeEnabled();
    await plan.getByLabel("新文件的機密等級").selectOption("RESTRICTED");
    const question = plan.getByTestId("folder-lower");
    await expect(question).toContainText("a.md");
    await expect(start).toBeDisabled();
    expect(await fits(page)).toBe(true);
    await question.getByLabel(choice).check();
    await start.click();
    await expect(plan).toContainText("已匯入 3 個檔案。");
    const sent = world.writes.filter((item) => item.url().includes("/imports")).map((item) => new URL(item.url()).searchParams);
    expect(Object.fromEntries(sent.map((item) => [item.get("folder_path"), item.get("classification")]))).toEqual({ "a.md": level, "b.md": "RESTRICTED", "sub/c.md": "RESTRICTED" });
    const changes = world.writes.filter((item) => item.url().endsWith("/classification"));
    expect(changes.map((item) => item.postDataJSON())).toEqual(Array.from({ length: raised }, () => ({ classification: "RESTRICTED" })));
  });
}

test("a paired browser raises a document only with the control token", async ({ page }, info) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const world = await open(page, { changed: "a.md" }, true);
  await page.getByTestId("folder-import").locator("input[type=file]").setInputFiles(folder(info));
  const plan = page.getByTestId("folder-plan");
  await plan.getByLabel("新文件的機密等級").selectOption("RESTRICTED");
  await plan.getByTestId("folder-lower").getByLabel(/把這些文件提高到/).check();
  const start = plan.getByRole("button", { name: "匯入 3 個檔案" });
  await expect(start).toBeDisabled();
  const field = plan.getByLabel(/已配對的瀏覽器不能執行此動作/);
  expect(await fits(page)).toBe(true);
  await field.fill("synthetic-control-value");
  await start.click();
  await expect(plan).toContainText("已匯入 3 個檔案。");
  const sentWith = (part: string): (string | undefined)[] => world.writes.filter((item) => item.url().includes(part)).map((item) => item.headers()["x-pados-control-token"]);
  expect(sentWith("/classification")).toEqual(["synthetic-control-value"]);
  expect(sentWith("/imports")).toEqual([undefined, undefined, undefined]);  // the rest goes with the session's own rights
});

test("a file that changes after the comparison fails alone", async ({ page }, info) => {
  const world = await open(page);
  const root = folder(info);
  await page.getByTestId("folder-import").locator("input[type=file]").setInputFiles(root);
  const plan = page.getByTestId("folder-plan");
  await expect(plan).toContainText("新增：3");
  writeFileSync(join(root, "a.md"), "another program wrote something much longer here");
  await plan.getByRole("button", { name: "匯入 3 個檔案" }).click();
  await expect(plan.getByTestId("folder-failed")).toContainText("a.md");
  await expect(plan.getByTestId("folder-failed")).toContainText("請重新選擇資料夾");
  await expect(plan).toContainText("已匯入 2 / 3。");
  expect(sentPaths(world)).toEqual(["b.md", "sub/c.md"]);
  const digests = world.writes.filter((item) => item.url().includes("/imports")).map((item) => new URL(item.url()).searchParams.get("sha256") ?? "");
  expect(digests.every((item) => /^[0-9a-f]{64}$/.test(item))).toBe(true);
});

test("a file whose answer was lost is not sent again", async ({ page }, info) => {
  const world = await open(page, { refuse: "b.md" });
  const section = page.getByTestId("folder-import");
  await section.locator("input[type=file]").setInputFiles(folder(info));
  const plan = page.getByTestId("folder-plan");
  await plan.getByRole("button", { name: "匯入 3 個檔案" }).click();
  const again = plan.getByRole("button", { name: /^繼續匯入/ });
  await expect(again).toBeVisible();
  const before = sentPaths(world).length;
  ["a.md", "b.md", "sub/c.md"].forEach((path) => world.stored.add(path));  // the server had finished them after all
  await again.click();
  await expect(plan).toContainText("已匯入 3 個檔案。");
  expect(sentPaths(world)).toHaveLength(before);
});

test("a kept original opens at the quotation", async ({ page }) => {
  await open(page);
  await page.getByLabel("想找什麼？").fill("方法");
  await page.keyboard.press("Enter");
  await page.getByTestId("knowledge-hit").getByRole("button", { name: "開啟證據" }).click();
  await page.getByRole("button", { name: "在原始檔案中開啟這個位置" }).click();
  const viewer = page.getByTestId("file-viewer");
  await expect(viewer.locator("mark")).toHaveText(/本研究會\s+比較三種方法/);
  await expect(viewer).toContainText("已標示引文（L3）。");
});

test("a document is found by its title and gets a review date", async ({ page }) => {
  const world = await open(page);
  const documents = page.getByTestId("knowledge-documents");
  await documents.getByLabel("標題中的文字").fill("nothing");
  await documents.getByRole("button", { name: "尋找文件" }).click();
  await expect(documents).toContainText("沒有符合的文件。");
  await documents.getByLabel("標題中的文字").fill("");
  await documents.getByRole("button", { name: /研究計畫/ }).click();
  await documents.locator("input[type=date]").fill("2027-06-01");
  await documents.getByRole("button", { name: "儲存日期" }).click();
  await expect(documents).toContainText("檢視日 2027-06-01");
  expect(world.writes[0].postDataJSON()).toEqual({ review_on: "2027-06-01" });
  const asked = page.waitForRequest((request) => request.url().includes("review_due=true"));
  await documents.getByLabel("需要檢視").check();
  await asked;
});

test("originals, old versions and old documents change only after a person confirms", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const world = await open(page);
  const upkeep = page.getByTestId("knowledge-upkeep");
  await upkeep.getByText("原始檔案：不保留").click();
  await expect(upkeep.getByTestId("originals")).toContainText("上限 2.0 GiB");
  await upkeep.getByRole("button", { name: "從現在起保留原始檔案" }).click();
  await expect(upkeep.getByText("原始檔案：新匯入的會保留")).toBeVisible();
  expect(world.writes[0].postDataJSON()).toEqual({ keep: true });

  await upkeep.getByTestId("old-versions").locator("summary").first().click();
  await upkeep.getByRole("button", { name: "顯示會移除的版本" }).click();
  await expect(upkeep.getByTestId("old-versions-preview")).toContainText("將移除 1 個舊版本");
  await expect(upkeep).toContainText("因為有內容引用而留著的舊版本：1");
  expect(world.writes).toHaveLength(1);
  await upkeep.getByRole("button", { name: "移除 1 個舊版本" }).click();
  await expect(upkeep).toContainText("已移除 1 個舊版本。");
  expect(world.writes[1].postDataJSON()).toEqual({ confirm: true, keep: 3, older_than_days: 180, confirmation: "c".repeat(64) });

  await upkeep.getByTestId("unlinked").locator("summary").first().click();
  await upkeep.getByRole("button", { name: "顯示這些文件" }).click();
  await upkeep.getByTestId("unlinked").getByLabel("機密等級").selectOption("CONFIDENTIAL");
  expect(await fits(page)).toBe(true);
  await upkeep.getByRole("button", { name: "加入這個專案" }).click();
  await expect(upkeep).toContainText("已加入這個專案：舊文件");
  expect(world.writes[2].postDataJSON()).toEqual({ classification: "CONFIDENTIAL" });
});

test("the old import page leads to the Knowledge page", async ({ page }) => {
  await open(page);
  await page.goto("/operator.html#/corpus");
  await page.getByTestId("corpus-moved").getByRole("button", { name: "前往知識庫" }).click();
  await expect(page).toHaveURL(/#\/knowledge/);
});
