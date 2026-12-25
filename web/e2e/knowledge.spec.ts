import { test, expect, type Page, type Request } from "@playwright/test";

// Mocked API: the Knowledge page's own behaviour. Upload as the raw body, a failed job with its reason and a retry,
// search → evidence with the anchor, a proposal decided by a person, and a removal that needs the preview and the
// control token. The real API and database are covered by scripts/dogfood/knowledge_e2e.py.
const project = "325f8168-efec-4818-99ac-b00a03d6accd";
const base = `/control/projects/${project}/knowledge`;
const doc = "aaaaaaaa-0000-4000-8000-000000000001";
const other = "aaaaaaaa-0000-4000-8000-000000000002";
const evidenceId = "eeeeeeee-0000-4000-8000-000000000001";
const relation = "bbbbbbbb-0000-4000-8000-000000000001";
const at = "2026-12-23T08:00:00+00:00";
const part = { kind: "MODEL", name: "onnx/model.onnx", version: "a".repeat(40), license: "MIT", source: `https://huggingface.co/a/model/resolve/${"a".repeat(40)}/onnx/model.onnx`, bytes: 118346824 };
const component = { model: "multilingual", state: "ENGINE_NOT_INSTALLED", command: "pados model embedding install", download_bytes: 175686656, installed_bytes: 236978176, parts: [part] };
const status = {
  state: "READY", reason: "CURRENT", next_step: null, command: null, project_classification: "INTERNAL",
  embedding: { model: "multilingual", state: "ENGINE_NOT_INSTALLED", index: { passages: 2, indexed: 0, other_model: 0 }, component },
  ocr: { engine: "tesseract", state: "OCR_ENGINE_NOT_INSTALLED", live_validation: "NOT_LIVE_VALIDATED" },
  malware_scanner: "NOT_CONFIGURED", reranker: { mode: "SHADOW", applied: false },
  formats: [{ label: "Markdown", extensions: [".md", ".markdown"], max_bytes: 10485760, needs_ocr: false },
    { label: "PNG", extensions: [".png"], max_bytes: 26214400, needs_ocr: true }],
};
const version = { id: "v1", ordinal: 1, file_name: "plan.md", format: "Markdown", size_bytes: 120, content_hash: "a".repeat(64), parser_version: "pados-knowledge-1",
  text_status: "READY", units: 2, chunks: 2, embedded_chunks: 0, warnings: [], malware_scan: "NOT_CONFIGURED", imported_by: "operator:control-token", imported_at: at };
const item = (id: string, title: string) => ({ id, title, original_title: title, title_override: null, tags: ["研究"], notes: "", classification: "INTERNAL", status: "ACTIVE",
  created_by: "p", created_at: at, updated_by: "p", updated_at: at, version_count: 1, latest_version: version, versions: [version] });
const job = (value: object) => ({ id: "j1", kind: "IMPORT", status: "FAILED", stage: "READING", progress: { done: 0, total: 0 }, file_name: "scan.png", size_bytes: 9, document_id: null,
  outcome: null, warnings: [], error_code: "OCR_ENGINE_NOT_INSTALLED", retryable: true, attempts: 1, created_by: "p", created_at: at, finished_at: at, ...value });

type World = { status: object; jobs: object[]; relation: string; removed: boolean; writes: Request[] };

async function open(page: Page, world: World): Promise<void> {
  await page.route("**/api/**", (route) => route.fulfill({ json: {} }));
  await page.route("**/api/projects", (route) => route.fulfill({ json: { projects: [] } }));
  await page.route(/\/api\/projects\?/, (route) => route.fulfill({ json: { projects: [{ id: project, name: "示範專案" }], pagination: { total: 1 } } }));
  await page.route("**/api/mission-control", (route) => route.fulfill({ json: { projects: [], projection_only: true, authority: "PADOS",
    system_health: { alive: true, configured: true, usable: true, ready: true, degraded: false, blocked: false, state: "ready", checks: [] } } }));
  await page.route((url) => url.pathname.startsWith(base), (route) => {
    const request = route.request();
    if (request.method() === "POST") world.writes.push(request);
    return route.fulfill(answer(world, new URL(request.url()).pathname.slice(base.length), request.method()));
  });
  await page.goto("/operator.html");
  await page.getByRole("button", { name: "Control Center" }).click();
  const menu = page.locator(".nav-menu"); // on a narrow screen the pages are behind it
  if (await menu.isVisible()) await menu.click();
  await page.getByRole("navigation", { name: "控制中心導覽" }).getByRole("button", { name: "知識庫 (Knowledge)" }).click();
  await page.locator("input[name=control-token]").fill("synthetic-control-value");
  await page.getByRole("button", { name: "使用 token" }).click();
  await page.locator("select[name=knowledge-project]").selectOption(project);
}

function answer(world: World, path: string, method: string): { status?: number; json: object } {
  const documents = world.removed ? [item(other, "引用文件")] : [item(doc, "研究計畫"), item(other, "引用文件")];
  if (path === "") return { json: { knowledge: world.status } };
  if (path === "/documents") return { json: { documents, total: documents.length, limit: 50, offset: 0 } };
  if (path === `/documents/${doc}`) return { json: { document: item(doc, "研究計畫") } };
  if (path === `/documents/${doc}/removal-preview`) return { json: { preview: { document_id: doc, title: "研究計畫", confirmation: "c".repeat(64),
    removes: { versions: 1, units: 2, evidence: 2, relationships: 1 } } } };
  if (path === `/documents/${doc}/remove`) { world.removed = true; return { json: { removal: {} } }; }
  if (path === "/originals") return { json: { originals: { keep: false, files: 0, bytes: 0, limit_bytes: 2147483648, changed_by: null, changed_at: null } } };
  if (path === "/jobs") return { json: { jobs: world.jobs } };
  if (path === "/reindex") return { status: 202, json: { job: job({ kind: "REINDEX", status: "QUEUED", error_code: null }) } };
  if (path === "/jobs/j1/retry" || path === "/imports") {
    world.jobs = [job({ status: "SUCCEEDED", outcome: "NEW_DOCUMENT", error_code: null, retryable: false, file_name: "plan.md" })];
    return { status: 202, json: { job: job({ status: "QUEUED", error_code: null }) } };
  }
  if (path === "/search") return { json: { query: "x", mode: "KEYWORD", semantic_unavailable: "ENGINE_NOT_INSTALLED", ceiling: "RESTRICTED", withheld_documents: 1, candidates_truncated: false,
    results: [{ evidence_id: evidenceId, document_id: doc, title: "研究計畫", classification: "INTERNAL", version: 1, file_name: "plan.md", unit: 1, section: "方法", anchor_label: "L3-5", quote: "比較三種方法", score: 0.1, keyword_score: 1, similarity: null }] } };
  if (path === `/evidence/${evidenceId}`) return { json: { evidence: { id: evidenceId, document_id: doc, title: "研究計畫", classification: "INTERNAL", version: 1, is_latest_version: true, file_name: "plan.md",
    content_hash: "a".repeat(64), unit: 1, section: "方法", anchor_label: "L3-5", start: 4, end: 10, quote: "比較三種方法", text: "本研究會比較三種方法。" } } };
  if (path === "/relationships" && method === "GET") return { json: { relationships: [{ id: relation, type: "CITES", status: world.relation, origin: "DETERMINISTIC", signal: "CITATION", note: "",
    evidence: [{ evidence_id: evidenceId, document_id: doc }], left: { id: doc, title: "研究計畫" }, right: { id: other, title: "引用文件" }, created_by: "p", created_at: at, decided_by: null, decided_at: null }] } };
  if (path === `/relationships/${relation}/confirm`) { world.relation = "CONFIRMED"; return { json: { relationship: {} } }; }
  return { status: 404, json: { error: { code: "KNOWLEDGE_NOT_FOUND", retryable: false, write_occurred: "NO" } } };
}

const world = (value: Partial<World> = {}): World => ({ status, jobs: [], relation: "PROPOSED", removed: false, writes: [], ...value });

test("a database that is not ready is explained with the command to run", async ({ page }) => {
  await open(page, world({ status: { ...status, state: "NOT_CONFIGURED", reason: "UPGRADE_AVAILABLE", next_step: "MIGRATE_DATABASE", command: "python -m pados.install migrate" } }));
  await expect(page.getByText("知識庫的資料庫版本比目前的 PADOS 舊。")).toBeVisible();
  await expect(page.getByTestId("knowledge-command")).toHaveText("python -m pados.install migrate");
  await expect(page.getByTestId("knowledge-import")).toHaveCount(0);
});

test("search by meaning is installed after its files and licences were accepted, and can be cancelled", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const state = world();
  const sha = "c".repeat(64);
  const offer = { offer_id: "f".repeat(64), model: "multilingual", download_bytes: component.download_bytes, unfinished_bytes: 0, installed_bytes: component.installed_bytes, parts: [{ ...part, sha256: sha }],
    disk: { needed_bytes: 7e8, free_bytes: 9e10, enough: true } };
  const sent: Request[] = [];
  let install: object | null = null;
  await page.route("**/control/embedding-model**", (route) => {
    const request = route.request();
    const row = { model: "multilingual", code: null, file: "onnx/model.onnx", done_bytes: 87843328, size_bytes: 175686656, updated_at: at };
    if (request.method() === "POST") { sent.push(request); install = { ...row, state: request.url().endsWith("/cancel") ? "CANCELLED" : "RUNNING" }; }
    return route.fulfill({ json: { embedding: { state: "ENGINE_NOT_INSTALLED", offer, install }, install } });
  });
  await open(page, state);
  const meaning = page.getByTestId("knowledge-meaning");
  await expect(meaning).toContainText("尚未安裝引擎與模型。");
  await expect(meaning).toContainText("168 MiB");
  await expect(page.getByTestId("knowledge-meaning-command")).toHaveText("pados model embedding install");
  const start = meaning.getByRole("button", { name: "下載並安裝" });
  await expect(start).toBeDisabled();
  await meaning.locator("summary").click();
  await expect(meaning).toContainText("授權 MIT");
  await expect(meaning).toContainText(part.source);
  await expect(meaning).toContainText(sha);
  await meaning.getByRole("checkbox").check();
  await start.click();
  await expect(meaning).toContainText("50%");
  await meaning.getByRole("button", { name: "取消", exact: true }).click();
  await expect(meaning).toContainText("已由您取消");
  expect(sent.map((item) => new URL(item.url()).pathname)).toEqual(["/control/embedding-model/install", "/control/embedding-model/cancel"]);
  expect(sent[0].postDataJSON()).toEqual({ offer_id: offer.offer_id, accept_licenses: true });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  expect(state.writes).toHaveLength(0);
});

test("after a change of the model the project can be indexed again", async ({ page }) => {
  const state = world({ status: { ...status, embedding: { model: "multilingual", state: "READY", index: { passages: 9, indexed: 3, other_model: 6 }, component: { ...component, state: "INSTALLED", download_bytes: 0 } } } });
  await open(page, state);
  const meaning = page.getByTestId("knowledge-meaning");
  await expect(meaning).toContainText("9 個段落中有 3 個已用新模型建立索引");
  await expect(page.getByTestId("knowledge-meaning-command")).toHaveCount(0);
  await meaning.getByRole("button", { name: "立即補齊索引" }).click();
  await expect.poll(() => state.writes.length).toBe(1);
  expect(new URL(state.writes[0].url()).pathname).toBe(`${base}/reindex`);
  expect(state.writes[0].postDataJSON()).toEqual({ document_id: null });
});

test("a file is sent as the raw body and its job is shown; a refused file is not sent", async ({ page }) => {
  const state = world();
  await open(page, state);
  const section = page.getByTestId("knowledge-import");
  await section.locator("input[type=file]").setInputFiles({ name: "tool.exe", mimeType: "application/octet-stream", buffer: Buffer.from("MZ") });
  await expect(section.getByText("tool.exe: 不接受這種檔案類型。")).toBeVisible();
  await expect(section.getByRole("button", { name: "匯入", exact: true })).toBeDisabled();
  await section.locator("input[type=file]").setInputFiles({ name: "plan.md", mimeType: "text/markdown", buffer: Buffer.from("# 計畫") });
  await section.getByRole("button", { name: "匯入", exact: true }).click();
  await section.getByText("已結束（1）").click();
  await expect(section.getByText("已加入為新文件。")).toBeVisible();
  expect(state.writes).toHaveLength(1);
  const sent = state.writes[0];
  expect(new URL(sent.url()).searchParams.get("file_name")).toBe("plan.md");
  expect(sent.headers()["content-type"]).toBe("application/octet-stream");
  expect(sent.headers()["x-pados-control-token"]).toBe("synthetic-control-value");
});

test("a failed import says why and can be tried again", async ({ page }) => {
  const state = world({ jobs: [job({})] });
  await open(page, state);
  const jobs = page.getByTestId("knowledge-jobs");
  await expect(jobs.getByText("這個檔案需要文字辨識（OCR）")).toBeVisible();
  await jobs.getByRole("button", { name: "再試一次" }).click();
  await expect(jobs.getByText("已結束（1）")).toBeVisible();
  expect(new URL(state.writes[0].url()).pathname).toBe(`${base}/jobs/j1/retry`);
});

test("a result opens its evidence at the anchor, and a proposal stays a proposal until a person decides", async ({ page }) => {
  await open(page, world());
  await page.getByLabel("想找什麼？").fill("方法");
  await page.keyboard.press("Enter");
  await expect(page.getByText(/僅依關鍵字搜尋。尚未安裝引擎與模型/)).toBeVisible();
  await expect(page.getByText("1 份高於 RESTRICTED 的文件未納入。")).toBeVisible();
  await page.getByTestId("knowledge-hit").getByRole("button", { name: "開啟證據" }).click();
  const evidence = page.getByTestId("knowledge-hit").getByTestId("knowledge-evidence");
  await expect(evidence.locator("mark")).toHaveText("比較三種方法");
  await expect(evidence).toContainText("L3-5");
  const relationship = page.getByTestId("knowledge-relationship");
  await expect(relationship).toContainText("建議，尚未確認");
  await relationship.getByRole("button", { name: "確認", exact: true }).click();
  await expect(relationship).toContainText("已由人員確認");
});

test("removal shows what goes and is sent only after the confirmation; the page fits 390 px", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const state = world();
  await open(page, state);
  const documents = page.getByTestId("knowledge-documents");
  await documents.getByRole("button", { name: /研究計畫/ }).click();
  await expect(documents.getByTestId("knowledge-version")).toContainText("plan.md");
  await documents.getByRole("button", { name: "從這個專案移除…" }).click();
  await expect(documents.getByTestId("removal-preview")).toContainText("1 個版本、2 個文字單位、2 筆證據引用與 1 筆關係");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  expect(state.writes).toHaveLength(0);
  await documents.getByRole("button", { name: "移除文件" }).click();
  await expect(documents.getByRole("button", { name: /研究計畫/ })).toHaveCount(0);
  expect(state.writes[0].postDataJSON()).toEqual({ confirm: true, confirmation: "c".repeat(64) });
});

test("a new version started inside a document appears among the import jobs", async ({ page }) => {
  const state = world();
  await open(page, state);
  const documents = page.getByTestId("knowledge-documents");
  await documents.getByRole("button", { name: /研究計畫/ }).click();
  await documents.getByText("加入新版本").click();
  await documents.locator("input[type=file]").setInputFiles({ name: "plan.md", mimeType: "text/markdown", buffer: Buffer.from("# 新計畫") });
  await documents.getByRole("button", { name: "匯入為新版本" }).click();
  await expect(page.getByTestId("knowledge-jobs").getByText("已結束（1）")).toBeVisible();
  expect(new URL(state.writes[0].url()).searchParams.get("document_id")).toBe(doc);
});

test("one failed poll does not end the tracking of an import", async ({ page }) => {
  const state = world({ jobs: [job({ status: "RUNNING", error_code: null, retryable: false, file_name: "plan.md", finished_at: null })] });
  await open(page, state);
  const jobs = page.getByTestId("knowledge-jobs");
  await expect(jobs.locator("[data-status=RUNNING]")).toBeVisible();
  let broken = true;  // also for the retries that every read makes by itself
  await page.route((url) => url.pathname === `${base}/jobs`, (route) => {
    if (!broken) return route.fallback();
    return route.fulfill({ status: 503, json: { error: { code: "KNOWLEDGE_UNAVAILABLE", retryable: true, write_occurred: "NO" } } });
  });
  await expect(jobs.getByRole("alert")).toBeVisible();
  broken = false;
  await expect(jobs.locator("[data-status=RUNNING]")).toBeVisible();  // the last known state stays
  state.jobs = [job({ status: "SUCCEEDED", outcome: "NEW_DOCUMENT", error_code: null, retryable: false, file_name: "plan.md" })];
  await expect(jobs.locator("[data-status=SUCCEEDED]")).toHaveCount(1);
  await expect(jobs.getByRole("alert")).toHaveCount(0);
});

test("the original file is compared with the recorded SHA-256 in the browser and is not sent", async ({ page }) => {
  const state = world();
  await open(page, state);
  const documents = page.getByTestId("knowledge-documents");
  await documents.getByRole("button", { name: /研究計畫/ }).click();
  await documents.getByRole("button", { name: "查看原始檔案" }).click();
  await documents.locator(".local-original input[type=file]").setInputFiles({ name: "other.md", mimeType: "text/markdown", buffer: Buffer.from("# 另一份") });
  const viewer = page.getByTestId("file-viewer");
  await expect(viewer.getByRole("heading", { name: "另一份" })).toBeVisible();
  await expect(viewer.getByText("這是另一個檔案")).toBeVisible();  // the recorded digest is another one
  expect(state.writes).toHaveLength(0);
});

test("pages without text are named in the import, the document and the evidence, in both languages", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const notes = ["NO_TEXT_ON_PAGES:3:3,7-8", "PAGE_FONTS_MISSING:1:7"];
  const scan = { ...item(doc, "掃描文件"), versions: [{ ...version, file_name: "scan.pdf", warnings: ["TEXT_FROM_OCR", ...notes] }] };
  await open(page, world({ jobs: [job({ status: "SUCCEEDED", outcome: "NEW_DOCUMENT", error_code: null, retryable: false, file_name: "scan.pdf", warnings: ["TEXT_FROM_OCR", ...notes] }),
    job({ id: "j2", error_code: "KNOWLEDGE_PAGES_EMPTY", retryable: false, file_name: "empty.pdf" })] }));
  await page.route((url) => url.pathname === `${base}/documents/${doc}`, (route) => route.fulfill({ json: { document: scan } }));
  await page.route((url) => url.pathname === `${base}/evidence/${evidenceId}`, (route) => route.fulfill({ json: { evidence: { id: evidenceId, document_id: doc, title: "掃描文件",
    classification: "INTERNAL", version: 1, is_latest_version: true, file_name: "scan.pdf", content_hash: null, unit: 1, section: null, anchor: { kind: "page", page: 1 }, anchor_label: "p. 1",
    page_notes: notes, start: 0, end: 2, quote: "比較", text: "比較三種方法" } } }));
  const jobs = page.getByTestId("knowledge-jobs");
  await expect(jobs).toContainText("所有頁面都找不到文字，因此沒有加入任何內容。");
  await jobs.getByText("其中有頁面找不到文字：1").click();
  await expect(jobs.getByText("有 3 頁找不到文字：第 3, 7-8 頁")).toBeVisible();
  await expect(jobs.getByText("第 7 頁的可能原因")).toBeVisible();
  const documents = page.getByTestId("knowledge-documents");
  await documents.getByRole("button", { name: /研究計畫/ }).click();
  await expect(documents.getByTestId("knowledge-version")).toContainText("有 3 頁找不到文字：第 3, 7-8 頁");
  const query = page.getByRole("searchbox", { name: "想找什麼？" });
  await query.fill("比較");
  await query.press("Enter");
  await page.getByTestId("knowledge-hit").getByRole("button").first().click();
  await expect(page.getByTestId("knowledge-evidence")).toContainText("有 3 頁找不到文字：第 3, 7-8 頁");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.getByRole("button", { name: "English", exact: true }).click();
  await expect(page.getByText("No text found on 3 pages: 3, 7-8").first()).toBeVisible();
  await expect(jobs).toContainText("No text was found on any page, so nothing was added.");
});
