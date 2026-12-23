import { test, expect, type Page, type Request } from "@playwright/test";

// Mocked API: the memory page and the Obsidian page. The real API, database and folder are covered by the PostgreSQL
// suites test_memory_desk_postgres.py and test_vault_postgres.py.
const project = "325f8168-efec-4818-99ac-b00a03d6accd";
const root = `/control/projects/${project}`;
const at = "2026-12-24T08:00:00+00:00";
const proposed = "aaaaaaaa-0000-4000-8000-000000000001";
const kept = "aaaaaaaa-0000-4000-8000-000000000002";
type Row = Record<string, unknown> & { id: string; state: string };
const row = (id: string, title: string, state: string, more: object = {}): Row => ({ id, type: "semantic", title, text: `${title}的內容`, truncated: false, state, version: 1, freshness: "CURRENT",
  used_by_workers: state === "HUMAN_CONFIRMED", source_type: "person_note", origin: { type: "HUMAN", actor: "operator:session" }, model: null, tokens: 9, replaces_id: null, created_at: at, updated_at: at, decision: null, ...more });
type World = { rows: Row[]; missing: object[]; edits: object[]; writes: Request[]; vault: object };
const edit = { path: "PADOS/示範/Memory/備份規則 aaaaaaaa.md", sha256: "b".repeat(64), title: "備份規則", target: "MEMORY_CANDIDATE", status: "READY", reason: "", replaces: kept,
  changes: [{ name: "text", before: "每天備份", after: "每週備份" }] };
const world = (value: Partial<World> = {}): World => ({ rows: [row(proposed, "備份規則", "CANDIDATE"), row(kept, "連接埠", "HUMAN_CONFIRMED", { freshness: "STALE", used_by_workers: false })], missing: [], edits: [], writes: [],
  vault: { state: "READY", setting: "PADOS_OBSIDIAN_VAULT", max_classification: "INTERNAL", vault: "筆記", folder: "PADOS/示範", exported_at: at, notes: 3 }, ...value });

function answer(state: World, request: Request): { status?: number; json: object } {
  const url = new URL(request.url()), path = url.pathname.slice(root.length), body = request.postData() ? request.postDataJSON() as Record<string, unknown> : {};
  const found = state.rows.find((item) => path.includes(item.id));
  if (path === "/memory") { const wanted = url.searchParams.get("state"), rows = state.rows.filter((item) => !wanted || item.state === wanted); return { json: { memories: rows, total: rows.length, counts: { CANDIDATE: 1 }, limit: 30, offset: 0 } }; }
  if (path === "/memory/results") return { json: { results: state.missing } };
  if (path.startsWith("/memory/results/")) { state.missing = []; return { json: { memory_id: proposed } }; }
  if (path === "/memory/notes") { state.rows = [row("aaaaaaaa-0000-4000-8000-000000000003", String(body.title), "CANDIDATE"), ...state.rows]; return { json: { memory_id: "aaaaaaaa-0000-4000-8000-000000000003" } }; }
  if (path === "/memory/check") return { json: { check: { compared: 2, marked_stale: 1, not_checked: 1 } } };
  if (found && path.endsWith("/confirm")) { state.rows = state.rows.map((item) => item === found ? { ...item, state: "HUMAN_CONFIRMED", used_by_workers: true } : item); return { json: {} }; }
  if (found) return { json: { memory: { ...found, replaces: null }, source_state: "NOT_CHECKED", history: [{ version: 1, state: "CANDIDATE", actor_type: "HUMAN", actor_id: "operator:session", gate: null, reason: null, replaced_by: null, created_at: at }],
    evidence: { source: "person:operator:session", source_hash: null, evidence: null, status: "EVIDENCE_UNAVAILABLE", result: null, run: null, contract: null, provider: null } } };
  if (path === "/vault") return { json: { vault: state.vault } };
  if (path === "/vault/preview") return { json: { edits: state.edits, counts: {} } };
  if (path === "/vault/import") { state.edits = state.edits.map((item) => ({ ...item, status: "IMPORTED" })); return { json: { proposals: [{ path: edit.path, target: edit.target, id: proposed, status: "PROPOSED" }] } }; }
  if (path === "/vault/export") return { json: { export: { folder: "PADOS/示範", written: 2, unchanged: 1, removed: 0, skipped: [{ path: edit.path, reason: "EDITED" }], left_out: { documents: 1, memory: 0, decisions: 0 } } } };
  return { status: 404, json: { detail: "NOT_FOUND" } };
}

async function open(page: Page, state: World, name: string): Promise<void> {
  await page.route("**/api/**", (route) => route.fulfill({ json: {} }));
  await page.route("**/api/projects", (route) => route.fulfill({ json: { projects: [] } }));
  await page.route("**/api/mission-control", (route) => route.fulfill({ json: { projects: [], projection_only: true, authority: "PADOS", system_health: { alive: true, configured: true, usable: true, ready: true, degraded: false, blocked: false, state: "ready", checks: [] } } }));
  await page.route("**/control/projects", (route) => route.fulfill({ json: { projects: [{ id: project, name: "示範專案" }] } }));
  await page.route(/\/api\/projects\?/, (route) => route.fulfill({ json: { projects: [{ id: project, name: "示範專案" }], pagination: { total: 1 } } }));
  await page.route((url) => url.pathname.startsWith(`${root}/`), (route) => {
    const request = route.request();
    if (request.method() === "POST") state.writes.push(request);
    if (request.url().endsWith("/vault/archive")) return route.fulfill({ body: "PK", contentType: "application/zip" });
    return route.fulfill(answer(state, request));
  });
  await page.goto("/operator.html");
  await page.getByRole("button", { name: "Control Center" }).click();
  const menu = page.locator(".nav-menu");
  if (await menu.isVisible()) await menu.click();
  await page.getByRole("navigation", { name: "控制中心導覽" }).getByRole("button", { name, exact: true }).click();
  await page.locator("input[name=control-token]").fill("synthetic-control-value");
  await page.getByRole("button", { name: "使用 token" }).click();
}

const fits = (page: Page): Promise<boolean> => page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth);

test("a proposed memory is read with its source and confirmed; workers get it only then", async ({ page }) => {
  const state = world();
  await open(page, state, "記憶");
  await expect(page.getByTestId("memory")).toHaveCount(2);
  await expect(page.getByTestId("memory").nth(1)).toContainText("來源已變更，內容過時");
  await page.getByRole("button", { name: "備份規則" }).click();
  const detail = page.getByTestId("memory-detail");
  await expect(detail).toContainText("不會提供給 worker");
  await expect(detail).toContainText("person:operator:session");
  await detail.getByRole("button", { name: "確認：提供給 worker" }).click();
  await expect(detail).toContainText("已生效（由人確認）");
  expect(state.writes.map((item) => [new URL(item.url()).pathname.split("/").pop(), item.postDataJSON()])).toEqual([["confirm", { version: 1, replaced_version: null }]]);
});

test("a note is saved as a proposal, the list is filtered, and sources are compared", async ({ page }) => {
  const state = world();
  await open(page, state, "記憶");
  const form = page.getByTestId("memory-note");
  await form.locator("input[name=memory-title]").fill("新筆記");
  await form.locator("textarea[name=memory-text]").fill("內容");
  await form.getByRole("button", { name: "存為提案" }).click();
  await expect(form).toContainText("已存為提案");
  await expect(page.getByTestId("memory-detail")).toContainText("新筆記的內容");
  await page.locator("select[name=memory-state]").selectOption("HUMAN_CONFIRMED");
  await expect(page.getByTestId("memory")).toHaveCount(1);
  await page.getByRole("button", { name: "與所有來源比對" }).click();
  await expect(page.getByTestId("memory-list")).toContainText("已比對 2 筆，1 筆標為過時，1 筆無法比對。");
});

test("an accepted result without a memory is shown and proposed again", async ({ page }) => {
  await open(page, world({ missing: [{ candidate_id: "c1", loop_id: "l1", title: "整理文件", decided_at: at }] }), "記憶");
  await page.getByTestId("memory-missing").getByRole("button", { name: "重新提案" }).click();
  await expect(page.getByTestId("memory-missing")).toHaveCount(0);
  await expect(page.getByTestId("memory-detail")).toBeVisible();
});

test("an edit from Obsidian is compared and imported as a proposal", async ({ page }) => {
  const state = world({ edits: [edit, { ...edit, path: "PADOS/示範/x.md", title: "衝突的", status: "CONFLICT" }] });
  await open(page, state, "Obsidian");
  const section = page.getByTestId("vault-import");
  await expect(section).toContainText("每天備份");
  await expect(section).toContainText("衝突：匯出之後 PADOS 中的內容已變更");
  await expect(section.getByRole("checkbox")).toHaveCount(1);
  await section.getByRole("checkbox").check();
  await section.getByRole("button", { name: "建立提案（1）" }).click();
  await expect(section).toContainText("已建立 1 個提案");
  expect(state.writes[0].postDataJSON()).toEqual({ items: [{ path: edit.path, sha256: edit.sha256 }] });
});

test("the folder is updated, the ZIP is saved, and a missing setting is explained", async ({ page }) => {
  const state = world();
  await open(page, state, "Obsidian");
  const section = page.getByTestId("vault-export");
  await section.getByRole("button", { name: "更新 vault 資料夾" }).click();
  await expect(section).toContainText("寫入 2 則，未變 1 則，移除 0 則。");
  await expect(section).toContainText("你修改過");
  const [download] = await Promise.all([page.waitForEvent("download"), section.getByRole("button", { name: "下載 ZIP" }).click()]);
  expect(download.suggestedFilename()).toBe("pados-notes-325f8168.zip");
  state.vault = { ...state.vault, state: "VAULT_NOT_CONFIGURED", vault: null };
  await page.reload();
  await open(page, state, "Obsidian");
  await expect(page.getByTestId("vault-export")).toContainText("請把 PADOS_OBSIDIAN_VAULT 設為你的 vault 資料夾");
  await expect(page.getByTestId("vault-import")).toHaveCount(0);
});

for (const name of ["記憶", "Obsidian"]) test(`${name} fits a phone`, async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await open(page, world({ edits: [{ ...edit, path: "很長的路徑".repeat(30) }] }), name);
  await expect(page.getByRole("heading", { level: 1, name, exact: true })).toBeVisible();
  if (name === "記憶") await page.getByRole("button", { name: "備份規則" }).click();
  await expect(page.getByTestId(name === "記憶" ? "memory-detail" : "vault-edit").first()).toBeVisible();
  expect(await fits(page)).toBe(true);
  if (process.env.PADOS_SHOTS) await page.screenshot({ path: `${process.env.PADOS_SHOTS}/${name}.png`, fullPage: true });
});
