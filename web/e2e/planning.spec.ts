import { test, expect, type Locator, type Page, type Route } from "@playwright/test";

// Mocked API: today, board, timeline, links, search and the project tools. The rules themselves (moves, circles, readiness,
// classification, import) are proven on PostgreSQL and by scripts/dogfood/planning_e2e.py.
const projectId = "325f8168-efec-4818-99ac-b00a03d6accd";
const otherId = "325f8168-efec-4818-99ac-b00a03d6acce";
const goalId = "aaaaaaaa-0000-4000-8000-000000000001";
type Row = Record<string, unknown>;
type Sent = { path: string; body: Row };

const day = (offset: number): string => { const at = new Date(); at.setDate(at.getDate() + offset); return `${at.getFullYear()}-${String(at.getMonth() + 1).padStart(2, "0")}-${String(at.getDate()).padStart(2, "0")}`; };
const closed = (reason: string): Row => ({ action: null, reason });
const card = (id: string, title: string, change: Row = {}): Row => ({ id, goal_id: goalId, parent_id: null, title, state: "READY", source: "DEPENDENCIES", waiting_for: [], waiting_outside: [], depends_on: [], work_kind: null, revision: 3, run: null,
  subtasks: 0, subtasks_done: 0, start_date: null, due_date: null, priority: "NORMAL", milestone_id: null, owner_label: "", moves: { DONE: { action: "REPORT_DONE", reason: null }, RUNNING: closed("MOVE_PADOS_DOES_NOT_RUN_THIS"),
    BLOCKED: closed("MOVE_BLOCKED_COMES_FROM_DEPENDENCIES"), FAILED: closed("MOVE_FAILED_COMES_FROM_A_RUN") }, ...change });

class Backend {
  sent: Sent[] = [];
  refusal: string | null = null;
  cards: Row[] = [card("t1", "列印手冊", { start_date: day(-3), due_date: day(-1), priority: "HIGH", milestone_id: "m1", owner_label: "小林" }),
    card("t2", "寄送手冊", { state: "BLOCKED", waiting_for: ["t1"], depends_on: ["t1"], due_date: day(-2) }), card("t3", "整理附錄")];

  planning(): Row {
    return { project: { id: projectId, name: "示範專案" }, states: ["READY", "BLOCKED", "RUNNING", "FAILED", "DONE"], closed_goals: 0, truncated: false, links: [], milestones: [{ id: "m1", title: "測試版", due_date: day(5), revision: 1, archived_at: null }],
      goals: [{ id: goalId, objective: "整理使用手冊", status: "ACTIVE", start_date: null, due_date: day(8), revision: 1, progress: { done: 0, total: 3 }, tasks: this.cards }],
      conflicts: [{ code: "DUE_BEFORE_PREREQUISITE", goal_id: goalId, task_id: "t2", other: "列印手冊" }] };
  }

  order = [projectId, otherId];

  portfolio(): Row[] {
    const row = { last_activity_at: "2026-12-01T08:00:00Z", quiet_for_days: 0, quiet: false, goals_open: 1, goals_reached: 0, tasks_done: 1, tasks_total: 4, overdue: 1 };
    const rows: Row[] = [{ ...row, id: projectId, name: "示範專案" }, { ...row, id: otherId, name: "安靜專案", quiet: true, quiet_for_days: 23, overdue: 0 }];
    return this.order.flatMap((id) => rows.filter((item) => item.id === id));
  }

  today(): Row {
    const item = { kind: "TASK", project_id: projectId, project_name: "示範專案", goal_id: goalId, goal_objective: "整理使用手冊", state: "READY" };
    return { today: day(0), soon_days: 7, accepted_days: 14, projects: 2, truncated: false, counts: { decisions: 1, overdue: 1, due_soon: 0, running: 0, blocked: 1, accepted: 0 },
      suggested: [{ kind: "DECISION", id: "d1", where: "CONTROL_CENTER", title: "整理使用手冊的計畫", project_id: projectId, project_name: "示範專案", goal_id: goalId, rule: 1, reasons: [{ code: "WAITS_FOR_YOU" }] },
        { ...item, task_id: "t1", title: "列印手冊", due_date: day(-1), rule: 2, reasons: [{ code: "OVERDUE", days: 1 }, { code: "UNLOCKS", count: 1 }] }],
      decisions: [{ id: "d1", kind: "PLAN", where: "CONTROL_CENTER", title: "整理使用手冊的計畫", project_id: projectId, project_name: "示範專案", goal_id: goalId }], overdue: [{ ...item, task_id: "t1", title: "列印手冊", due_date: day(-1) }], due_soon: [], running: [], accepted: [],
      blocked: [{ ...item, state: "BLOCKED", task_id: "t2", title: "寄送手冊", due_date: null, waiting_for: ["列印手冊"], waiting_outside: [{ withheld: true, title: null, project_name: null }] }],
      goals: [{ id: goalId, project_id: projectId, project_name: "示範專案", objective: "整理使用手冊", status: "ACTIVE", due_date: null, done: 1, total: 4, overdue: false }],
      quiet_days: 14, portfolio: this.portfolio(), conflicts: { count: 2, ahead_days: 60, too_early: [{ project_id: projectId, project_name: "示範專案", goal_id: goalId, task_id: "t1", title: "列印手冊", due_date: day(1), other: { withheld: true, title: null, project_name: null, due_date: null } }],
        same_day: [{ date: day(3), items: [{ project_id: projectId, project_name: "示範專案", goal_id: goalId, task_id: "t2", title: "寄送手冊" }, { project_id: otherId, project_name: "安靜專案", goal_id: goalId, task_id: null, title: "收尾" }] }] } };
  }

  goalPage(): Row {
    return { goal: { id: goalId, project_id: projectId, version_id: goalId, version: 1, status: "ACTIVE", content_hash: "a".repeat(64), closed: false, confirmed_version: 1, objective: "整理使用手冊", desired_outcomes: ["a"], success_criteria: ["b"], constraints: [], versions: [] },
      tasks: this.cards.map((row, position) => ({ ...row, position, description: "", acceptance_criteria: [], reported_done_at: null, archived_at: null })), archived_tasks: [], plans: [], model_ready: null, history: [],
      preview: { steps: [], left_out: [], digest: "d", can_submit: false, refusal: "PLAN_HAS_NO_STEPS", differs_from_plan: null }, schedule: { start_date: null, due_date: day(8), revision: 1 }, milestones: this.planning().milestones,
      links: [{ id: "l1", relation: "DEPENDS_ON", direction: "OUT", own_goal_id: goalId, own_task_id: null, finished: false, gone: false, withheld: true, project_id: null, project_name: null, goal_id: null, task_id: null, title: null, due_date: null }] };
  }

  search(url: URL): Row {
    const hit = { project_id: projectId, project_name: "示範專案", project_archived: false, status: "" };
    return { query: url.searchParams.get("q"), more: [], unavailable: { documents: "KNOWLEDGE_UNAVAILABLE" },
      groups: { projects: [], goals: [], tasks: [{ ...hit, id: "t1", goal_id: goalId, title: "列印手冊" }], files: [], documents: [], results: [], memory: [] } };
  }

  searchText(url: URL): Row {
    const hit = { project_id: projectId, project_name: "示範專案", project_archived: false, classification: "INTERNAL" };
    return { query: url.searchParams.get("q"), ceiling: url.searchParams.get("ceiling"), documents: [{ ...hit, id: "e1", document_id: "doc1", title: "印刷規格", text: "列印時使用再生紙。", place: "L3-5", version: 2, by: "WORDS" }],
      memories: [{ ...hit, id: "m1", title: "紙張", text: "列印用 A4。", state: "CONFIRMED", freshness: "CURRENT", by: "MEANING" }], memory_search: { mode: "HYBRID", reason: null }, withheld: { documents: url.searchParams.get("ceiling") === "RESTRICTED" ? 0 : 2, projects: 0 }, more: [], not_reached: [], unavailable: {} };
  }

  progress(): Row {
    return { quiet_days: 14, project: this.portfolio().find((row) => row.id === projectId), goals: [{ id: goalId, objective: "整理使用手冊", status: "ACTIVE", closed: false, due_date: day(8), done: 1, total: 4 }] };
  }

  read(url: URL): unknown {
    const root = `/control/projects/${projectId}`;
    const reads: Record<string, () => unknown> = { "/control/today": () => this.today(), "/control/search": () => this.search(url), "/control/search/text": () => this.searchText(url), [`${root}/progress`]: () => this.progress(), [`${root}/planning`]: () => this.planning(), [`${root}/goals/${goalId}`]: () => this.goalPage(),
      "/control/projects": () => ({ projects: [{ id: projectId, name: "示範專案", status: "ACTIVE" }, { id: otherId, name: "舊專案", status: "ARCHIVED" }] }), [`${root}/goal-map`]: () => ({ project_id: projectId, goals: [], closed_goals: 0, truncated: false }),
      [`${root}/work`]: () => ({ project: { id: projectId, name: "示範專案", status: "ACTIVE", description: "" }, goals: [], work_requests: [], plans: [], loops: [], candidates: [], events: [] }), [`${root}/export/tasks-csv`]: () => ({ file_name: "pados-demo-tasks.csv", content: "\ufeffgoal\r\n" }),
      [`${root}/context-summary`]: () => ({ context: { memory_counts: [] } }), [`${root}/messages`]: () => ({ messages: [] }),
      [`${root}/documents`]: () => ({ documents: [], truncated: false, writable: true, reconciliation: { state: "CLEAN", pending: 0, failed: [], unaudited: [] } }) };
    return reads[url.pathname]?.() ?? {};
  }

  async answer(route: Route): Promise<void> {
    const request = route.request();
    const url = new URL(request.url());
    if (request.method() === "GET") return route.fulfill({ json: this.read(url) });
    const body = (request.postDataJSON() ?? {}) as Row;
    this.sent.push({ path: url.pathname, body });
    if (this.refusal) return route.fulfill({ status: 409, json: { detail: this.refusal } });
    if (url.pathname === "/control/project-order") { this.order = body.order as string[]; return route.fulfill({ json: this.today() }); }
    if (url.pathname.endsWith("/report")) this.cards = this.cards.map((row) => url.pathname.includes(`/${String(row.id)}/`) ? { ...row, state: "DONE", source: "PERSON" } : row);
    if (url.pathname.endsWith("/import/preview")) return route.fulfill({ json: { goals: [{ objective: "搬遷", tasks: 2, dependencies: 1, same_name_exists: true }], milestones_new: 1, milestones_reused: 0, digest: "e".repeat(64), source_project: "來源", left_out: { links_to_other_goals: 1, closed_goals: 0 } } });
    return route.fulfill({ json: this.goalPage() });
  }
}

async function open(page: Page, name: string): Promise<Backend> {
  const backend = new Backend();
  await page.route("**/api/**", (route) => route.fulfill({ json: {} }));
  await page.route("**/api/projects", (route) => route.fulfill({ json: { projects: [] } }));
  await page.route("**/api/mission-control", (route) => route.fulfill({ json: { projects: [], system_health: { checks: [], state: "ready" } } }));
  await page.route(/\/control\//, (route) => backend.answer(route));
  await page.goto("/operator.html");
  await page.getByRole("button", { name: "Control Center" }).click();
  const menu = page.getByRole("button", { name: "選單" });
  if (await menu.isVisible()) await menu.click();
  await page.getByRole("navigation", { name: "控制中心導覽" }).getByRole("button", { name, exact: true }).click();
  await page.locator("input[name=control-token]").fill("synthetic-control-value");
  await page.getByRole("button", { name: "使用 token" }).click();
  return backend;
}

const column = (page: Page, state: string): Locator => page.locator(`[data-column="${state}"]`);
/** What sticks out of the screen at the right, so that a failure names it. */
const wide = (page: Page): Promise<string[]> => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth ? [] : [...document.querySelectorAll("main *")]
  .filter((item) => item.getBoundingClientRect().right > window.innerWidth + 1).map((item) => `${item.tagName}.${item.getAttribute("class") ?? ""}`).slice(0, 8));

test("a card moves only where the service leads, and a refused move says why", async ({ page }) => {
  const backend = await open(page, "看板");
  await expect(column(page, "READY").locator("[data-card]")).toHaveCount(2);
  await column(page, "READY").locator('[data-card="整理附錄"]').dragTo(column(page, "RUNNING"));
  await expect(page.getByTestId("board-answer")).toContainText("PADOS 不會執行");
  expect(backend.sent).toEqual([]);
  await column(page, "READY").locator('[data-card="整理附錄"]').dragTo(column(page, "DONE"));
  await expect(column(page, "DONE").locator('[data-card="整理附錄"]')).toBeVisible();
  expect(backend.sent[0].path).toContain("/tasks/t3/report");
  expect(backend.sent[0].body).toEqual({ done: true, expected_revision: 3 });
});

test("the board works with the keyboard and keeps the card in place when the server refuses", async ({ page }) => {
  const backend = await open(page, "看板");
  backend.refusal = "TASK_CHANGED_SINCE_READ";
  const move = page.getByRole("combobox", { name: "將「列印手冊」移到" });
  await move.focus();
  await expect(move).toBeFocused();
  await move.selectOption("DONE");
  await expect(page.getByRole("alert")).toContainText("您開啟後任務已有變更");
  await expect(column(page, "READY").locator('[data-card="列印手冊"]')).toBeVisible();
});

test("the timeline shows conflicts, undated items and the same facts as a table", async ({ page }) => {
  await open(page, "時程");
  await expect(page.getByTestId("timeline-conflicts")).toContainText("比它等待的「列印手冊」更早到期");
  await expect(page.getByTestId("timeline-chart")).toBeVisible();
  await expect(page.getByTestId("timeline-undated")).toContainText("整理附錄");
  await page.getByRole("button", { name: "表格", exact: true }).click();
  await expect(page.locator('[data-row="寄送手冊"]')).toContainText("列印手冊");
  await expect(page.locator('[data-row="列印手冊"]')).toContainText("已逾期");
});

test("today explains its order and only opens things", async ({ page }) => {
  const backend = await open(page, "今天");
  const order = page.getByTestId("today-suggested").getByRole("listitem");
  await expect(order.first()).toContainText("等您決定");
  await expect(page.locator('[data-rule="2"]')).toContainText("逾期 1 天、有 1 項在等它");
  await expect(page.getByTestId("today-blocked")).toContainText("•••");
  await page.getByTestId("today-suggested").getByRole("button", { name: "列印手冊" }).click();
  await expect(page.getByTestId("task-state")).toBeVisible();
  expect(backend.sent).toEqual([]);
});

test("today shows every project, says which is quiet and why, and keeps the order the person sets", async ({ page }) => {
  const backend = await open(page, "今天");
  const rows = page.getByTestId("today-portfolio").locator("[data-project]");
  await expect(rows).toHaveCount(2);
  await expect(rows.nth(1)).toContainText("23 天沒有動靜");
  await expect(page.getByTestId("today-portfolio")).toContainText("14 天內沒有任何紀錄");
  await expect(page.getByTestId("today-summary")).toContainText("不是 AI 撰寫");
  await expect(page.getByTestId("today-conflicts").locator("[data-clash]")).toHaveCount(2);
  await page.getByRole("button", { name: "將 安靜專案 往上移" }).press("Enter");
  await expect(rows.first()).toContainText("安靜專案");
  expect(backend.sent).toEqual([{ path: "/control/project-order", body: { order: [otherId, projectId], expected: [projectId, otherId] } }]);
  await expect(page.getByRole("button", { name: "將 安靜專案 往下移" })).toBeFocused();
});

test("a search is in the address, finds text, and its hits open the item itself", async ({ page }) => {
  await open(page, "搜尋");
  await page.locator("input[name=search-query]").fill("列印");
  expect(page.url()).not.toContain("q=");  // typed is not searched
  await page.locator("input[name=search-query]").press("Enter");
  await expect(page.getByTestId("search-text-documents")).toContainText("列印時使用再生紙");
  await expect(page.getByTestId("search-text-documents")).toContainText("內部");
  await page.locator("select[name=search-level]").selectOption("INTERNAL");
  await expect(page.getByTestId("search-withheld")).toContainText("2 份文件");
  await expect(page.getByTestId("search-memory-way")).toHaveText("已依文字與語意尋找記憶。");
  await expect(page.getByTestId("search-text-memories")).toContainText("意思相近");
  await page.getByTestId("search-text-memories").getByRole("button", { name: "紙張" }).click();
  await expect(page).toHaveURL(new RegExp(`#/memory\\?project=${projectId}&memory=m1$`));
  await page.goBack();
  await expect(page.locator("input[name=search-query]")).toHaveValue("列印");
  await page.getByTestId("search-text-documents").getByRole("button", { name: "印刷規格" }).click();
  await expect(page).toHaveURL(/#\/knowledge\?.*document=doc1/);
});

test("a goal on the project page opens", async ({ page }) => {
  await open(page, "專案 Projects");
  await expect(page.getByTestId("project-list").getByRole("progressbar").first()).toBeVisible();
  await page.getByRole("button", { name: "開啟 示範專案" }).click();
  await page.getByTestId("project-progress").getByRole("button", { name: "整理使用手冊" }).click();
  await expect(page).toHaveURL(new RegExp(`#/goals\\?project=${projectId}&goal=${goalId}`));
});

test("the task editor sends the planning with the revision, and a withheld link has no name", async ({ page }) => {
  const backend = await open(page, "看板");
  await page.getByRole("button", { name: "列印手冊", exact: true }).click();
  const editor = page.getByTestId("task-editor");
  await expect(editor.locator("input[name=task-owner]")).toHaveValue("小林");
  await editor.locator("input[name=task-due]").fill("2027-01-05");
  await editor.locator("select[name=task-priority]").selectOption("URGENT");
  await editor.getByRole("button", { name: "儲存", exact: true }).click();
  await expect.poll(() => backend.sent.at(-1)?.path).toContain("/tasks/t1/edit");
  expect(backend.sent.at(-1)?.body).toMatchObject({ expected_revision: 3, planning: { due_date: "2027-01-05", priority: "URGENT", milestone_id: "m1", owner_label: "小林" } });
  await expect(page.getByTestId("goal-links")).toContainText("對方專案的機密等級較高");
});

test("search names an area it could not read and opens a task", async ({ page }) => {
  await open(page, "搜尋");
  await page.locator("input[name=search-query]").fill("列印");
  await page.locator("input[name=search-query]").press("Enter");
  await expect(page.getByTestId("search-documents")).toContainText("無法搜尋這個範圍");
  await page.getByTestId("search-tasks").getByRole("button", { name: "列印手冊" }).click();
  await expect(page.getByTestId("task-editor")).toBeVisible();
});

test("a project can be exported, imported after a preview, and archived", async ({ page }) => {
  const backend = await open(page, "專案 Projects");
  await expect(page.getByTestId("project-list")).not.toContainText("舊專案");
  await page.getByLabel("顯示已封存的專案（1）").check();
  await expect(page.getByTestId("project-list")).toContainText("舊專案");
  await page.getByRole("button", { name: "開啟 示範專案" }).click();
  const tools = page.getByTestId("project-tools");
  const download = page.waitForEvent("download");
  await tools.getByRole("button", { name: "匯出任務（CSV）" }).click();
  expect((await download).suggestedFilename()).toBe("pados-demo-tasks.csv");
  await tools.locator("input[name=plan-file]").setInputFiles({ name: "x.json", mimeType: "application/json", buffer: Buffer.from("nope") });
  await expect(tools).toContainText("這不是 JSON 檔");
  await tools.locator("input[name=plan-file]").setInputFiles({ name: "x.json", mimeType: "application/json", buffer: Buffer.from("{\"goals\":[]}") });
  await expect(page.getByTestId("import-preview")).toContainText("已有同名的進行中目標");
  expect(backend.sent.map((item) => item.path.split("/").at(-1))).toEqual(["preview"]);
  await page.getByTestId("import-preview").getByRole("button", { name: "匯入" }).click();
  await expect(tools).toContainText("新目標都是草稿");
  expect(backend.sent.at(-1)?.body).toMatchObject({ expected_digest: "e".repeat(64) });
  page.once("dialog", (dialog) => void dialog.accept());
  await tools.getByRole("button", { name: "封存專案" }).click();
  await expect.poll(() => backend.sent.at(-1)).toEqual({ path: `/control/projects/${projectId}/archive`, body: { expected_name: "示範專案" } });
});

for (const name of ["今天", "看板", "時程", "搜尋", "專案 Projects"]) {
  test(`${name} fits a phone`, async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await open(page, name);
    await page.waitForLoadState("networkidle");
    if (name === "時程") await expect(page.getByTestId("timeline-table")).toBeVisible();  // the table comes first on a phone
    expect(await wide(page)).toEqual([]);
  });
}
