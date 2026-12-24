import { test, expect, type Page, type Route } from "@playwright/test";

// Mocked API: the pages of the web work loop. The mock keeps just enough state to answer like the server; the real rules
// (cycles, revisions, approvals) are proven on PostgreSQL by tests/integration and scripts/dogfood/work_management_e2e.py.
const projectId = "325f8168-efec-4818-99ac-b00a03d6accd";
const goalId = "aaaaaaaa-0000-4000-8000-000000000001";
const loopId = "bbbbbbbb-0000-4000-8000-000000000002";
const approvalId = "cccccccc-0000-4000-8000-000000000003";
type Row = Record<string, unknown>;
type Sent = { method: string; path: string; body: Row };

const task = (id: string, title: string, change: Row = {}): Row => ({ id, parent_id: null, position: 0, title, description: "", acceptance_criteria: [], work_kind: "CHECK_LINKS", revision: 1,
  reported_done_at: null, archived_at: null, state: "READY", source: "DEPENDENCIES", waiting_for: [], waiting_outside: [], subtasks: 0, subtasks_done: 0, run: null, depends_on: [],
  start_date: null, due_date: null, priority: "NORMAL", milestone_id: null, owner_label: "", ...change });
const goal = (change: Row = {}): Row => ({ id: goalId, project_id: projectId, version_id: goalId, version: 1, status: "ACTIVE", content_hash: "a".repeat(64), closed: false, confirmed_version: 1, objective: "整理使用手冊",
  desired_outcomes: ["沒有壞連結"], success_criteria: ["每個連結都能開啟"], constraints: [], versions: [], ...change });
const run = { kind: "LOOP", id: loopId, project_id: projectId, project_name: "示範專案", objective: "整理使用手冊", status: "RUNNING", goal_id: goalId, step: { sequence: 2, title: "檢查附錄", status: "READY" }, steps_total: 3, steps_passed: 1,
  elapsed_seconds: 75, last_activity_at: "2026-12-23T02:00:00Z", job_id: null, job_status: null, worker_type: "COMMAND", stale: false, finished: false, code: null, reason: null,
  actions: [{ id: "step", method: "POST", path: `/control/loops/${loopId}/step`, authority: "SESSION" }, { id: "pause", method: "POST", path: `/control/loops/${loopId}/pause`, authority: "CONTROL_TOKEN" },
    { id: "cancel", method: "POST", path: `/control/loops/${loopId}/cancel`, authority: "SESSION" }] };
const factory = { kind: "FACTORY", id: "20261223-0a1b2c3d", status: "WAITING_FOR_DECISION", goal: "Tidy the parser", repository: "repo", branch: "factory/x", agent_calls: 3, tasks_done: 0, tasks: [{ task_id: "t1", objective: "Split it", status: "WAITING_DECISION", attempts: 2, problem: null }],
  decisions: [{ decision_id: "abc", task_id: "t1", kind: "REPAIR_LIMIT", question: "Go on?", options: ["RETRY"], branch: null, commands: ["pados factory decide 20261223-0a1b2c3d abc RETRY"] }], command: null };
const decisions = [
  { id: `approval:${approvalId}`, kind: "PLAN", where: "CONTROL_CENTER", project_id: projectId, project_name: "示範專案", goal_id: goalId, approval_id: approvalId, version: 1, title: "整理使用手冊的計畫", evidence: { steps: [{ sequence: 1, task_id: "t", title: "檢查首頁", work_kind: "CHECK_LINKS" }], left_out: [], request_text: "整理使用手冊" } },
  { id: "approval:r", kind: "RESULT", where: "SECURITY_KEY", project_id: projectId, project_name: "示範專案", goal_id: null, approval_id: "r", title: "結果待接受", evidence: { verification_status: "PASSED" } },
  { id: "factory:x", kind: "FACTORY", where: "TERMINAL", project_id: null, project_name: "repo", goal_id: null, approval_id: null, title: "Go on?", commands: factory.decisions[0].commands, evidence: { task_id: "t1", started_from: "ISSUE" } },
];
const setting = (key: string, value: unknown, change: Row = {}): Row => ({ key, value, source: "DEFAULT", editable: false, after_restart: null, minimum: null, maximum: null, choices: null, ...change });

class Backend {
  sent: Sent[] = [];
  goals: Row[] = [];
  tasks: Row[] = [];
  mapTasks: Row[] = [];
  refuse: Record<string, { status: number; detail: string }> = {};
  settings: Row = { revision: 0, restart_required: false, history: [], sections: [
    { id: "work", settings: [setting("PADOS_APPROVAL_TTL_SECONDS", 86400, { editable: true, minimum: 300, maximum: 604800 })] }, { id: "protected", settings: [setting("PADOS_DB_PASSWORD", "SET", { source: "ENVIRONMENT" })] }] };

  page(): Row {
    return { status: "ok", goal: this.goals[0] ?? goal(), tasks: this.tasks, archived_tasks: [], plans: [], model_ready: null, history: [], schedule: { start_date: null, due_date: null, revision: 0 }, milestones: [], links: [],
      preview: { steps: this.tasks.map((item, index) => ({ sequence: index + 1, task_id: item.id, title: item.title, work_kind: "CHECK_LINKS" })), left_out: [], digest: "d", can_submit: this.tasks.length > 0, refusal: this.tasks.length ? null : "PLAN_HAS_NO_STEPS", differs_from_plan: null } };
  }

  write(path: string, method: string, body: Row): Row {
    if (path.endsWith("/goals")) { this.goals = [goal({ objective: body.objective, status: "DRAFT", confirmed_version: null })]; return { goal: this.goals[0] }; }
    if (path.endsWith("/tasks")) this.tasks = [...this.tasks, task(`t${this.tasks.length + 1}`, String(body.title), { position: this.tasks.length, parent_id: body.parent_id })];
    if (path.endsWith("/confirm")) this.goals = [goal({ ...this.goals[0], status: "ACTIVE", confirmed_version: 1 })];
    if (method === "PUT") this.settings = { ...this.settings, revision: 1, restart_required: true, sections: [{ id: "work", settings: [setting("PADOS_APPROVAL_TTL_SECONDS", 86400, { editable: true, source: "OWNER_SETTINGS", after_restart: Number(body.value) })] }] };
    return path.includes("/settings/") ? this.settings : this.page();
  }

  async answer(route: Route): Promise<void> {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    const refusal = Object.entries(this.refuse).find(([end]) => path.endsWith(end))?.[1];
    if (request.method() !== "GET") {
      const body = (request.postDataJSON() ?? {}) as Row;
      this.sent.push({ method: request.method(), path, body });
      if (refusal) return route.fulfill({ status: refusal.status, json: { detail: refusal.detail } });
      return route.fulfill({ json: this.write(path, request.method(), body) });
    }
    if (refusal) return route.fulfill({ status: refusal.status, json: { detail: refusal.detail } });
    const reads: Record<string, unknown> = { "/control/projects": { projects: [{ id: projectId, name: "示範專案" }] }, "/control/runs": { loops: [run], jobs: [], truncated: false, silent_after_seconds: 600 },
      "/control/factory-runs": { runs: [factory], truncated: false }, "/control/decisions": { items: decisions, truncated: false }, "/control/settings": this.settings,
      "/control/recovery": { truncated: false, recent_days: 14, items: [{ ...run, status: "FAILED_RECOVERABLE", severity: "FAILED", code: "COMMAND_FAILED", advice: "RESUME_OR_STOP", actions: [{ id: "resume", method: "POST", path: `/control/loops/${loopId}/resume`, authority: "CONTROL_TOKEN" }] }] },
      [`/control/projects/${projectId}/goals`]: { goals: this.goals }, [`/control/projects/${projectId}/goal-map`]: { project_id: projectId, goals: [{ id: goalId, objective: "整理使用手冊", status: "ACTIVE", version: 1, tasks: this.mapTasks, links: [] }], closed_goals: 0, truncated: false },
      [`/control/projects/${projectId}/work-map`]: { project: { id: projectId, name: "示範專案" }, work_requests: [], approvals: [], goals: [], plans: [], loops: [], candidates: [], execution: { iterations: [], jobs: [], artifacts: [] } } };
    return route.fulfill({ json: reads[path] ?? (path.includes("/goals/") ? this.page() : {}) });
  }
}

async function open(page: Page, backend: Backend): Promise<void> {
  await page.route("**/api/**", (route) => route.fulfill({ json: {} }));
  await page.route("**/api/projects", (route) => route.fulfill({ json: { projects: [] } }));
  await page.route("**/api/mission-control", (route) => route.fulfill({ json: { projects: [], system_health: { checks: [], state: "ready" } } }));
  await page.route(/\/control\//, (route) => backend.answer(route));
  await page.goto("/operator.html");
  await page.getByRole("button", { name: "Control Center" }).click();
}

const navigation = (page: Page) => page.getByRole("navigation", { name: "控制中心導覽" });
async function go(page: Page, name: string): Promise<void> {
  await navigation(page).getByRole("button", { name, exact: true }).click();
}
async function useToken(page: Page): Promise<void> {
  await page.locator("input[name=control-token]").fill("synthetic-control-value");
  await page.getByRole("button", { name: "使用 token" }).click();
}

test("a goal with tasks becomes a plan, and a refused cycle names the tasks", async ({ page }) => {
  const backend = new Backend();
  await open(page, backend);
  await go(page, "目標與任務");
  await useToken(page);
  const form = page.getByTestId("new-goal");
  await form.locator("input[name=objective]").fill("整理使用手冊");
  await expect(form.getByRole("button", { name: "建立目標" })).toBeDisabled();  // outcomes and criteria are required
  await form.locator("textarea[name=outcomes]").fill("沒有壞連結");
  await form.locator("textarea[name=criteria]").fill("每個連結都能開啟\n沒有例外");
  await form.getByRole("button", { name: "建立目標" }).click();
  expect(backend.sent[0].body).toMatchObject({ objective: "整理使用手冊", success_criteria: ["每個連結都能開啟", "沒有例外"] });

  for (const title of ["檢查首頁", "檢查附錄"]) {
    await page.getByTestId("new-task").locator("input[name=task-title]").fill(title);
    await page.getByTestId("new-task").getByRole("button", { name: "新增任務" }).click();
    await expect(page.locator(`[data-task="${title}"]`)).toBeVisible();
  }
  page.once("dialog", (dialog) => void dialog.accept());
  await page.getByRole("button", { name: "確認目標" }).click();
  await expect(page.getByTestId("goal-status").locator('[data-code="ACTIVE"]').first()).toBeVisible();

  await page.locator('[data-task="檢查附錄"] .map-row-main').click();
  backend.refuse = { "/dependencies": { status: 409, detail: "TASK_DEPENDENCY_CYCLE: 檢查首頁 → 檢查附錄 → 檢查首頁" } };
  await page.getByTestId("task-dependencies").locator("select").selectOption({ label: "檢查首頁" });
  await page.getByTestId("task-dependencies").getByRole("button", { name: "加入相依" }).click();
  await expect(page.getByText("這些任務會永遠互相等待：")).toBeVisible();
  await expect(page.getByTestId("refusal-detail")).toHaveText("檢查首頁 → 檢查附錄 → 檢查首頁");
  await expect(page.getByTestId("task-state")).toContainText("依相依關係計算");  // a state is shown with its source, never edited

  await expect(page.getByTestId("plan-steps").getByRole("listitem")).toHaveCount(2);
  await page.getByRole("button", { name: "提出計畫", exact: true }).click();
  await expect.poll(() => backend.sent.at(-1)?.path).toContain("/plans");
  expect(backend.sent.at(-1)?.body).toMatchObject({ expected_digest: "d" });
});

test("another person's change is never overwritten silently", async ({ page }) => {
  const backend = new Backend();
  backend.goals = [goal()];
  backend.tasks = [task("t1", "檢查首頁")];
  await open(page, backend);
  await go(page, "目標與任務");
  await useToken(page);
  await page.getByRole("button", { name: "整理使用手冊" }).click();
  await page.locator('[data-task="檢查首頁"] .map-row-main').click();
  const editor = page.getByTestId("task-editor");
  await editor.locator("input[name=task-title]").fill("我的標題");
  backend.refuse = { "/edit": { status: 409, detail: "TASK_CHANGED_SINCE_READ" } };
  await editor.getByRole("button", { name: "儲存", exact: true }).click();
  await expect(page.getByText("您開啟後任務已有變更")).toBeVisible();
  backend.refuse = {};
  backend.tasks = [task("t1", "別人的標題", { revision: 2 })];
  await page.getByRole("button", { name: "再試一次" }).click();
  await expect(page.getByTestId("stale-note")).toContainText("別人的標題");
  await expect(editor.locator("input[name=task-title]")).toHaveValue("我的標題");
  await expect(editor.getByRole("button", { name: "儲存", exact: true })).toBeDisabled();
  await page.getByRole("button", { name: "保留我的內容並繼續" }).click();
  await editor.getByRole("button", { name: "儲存", exact: true }).click();
  expect(backend.sent.at(-1)?.body).toMatchObject({ title: "我的標題", expected_revision: 2 });
});

test("a slow read never brings an older page back over a change", async ({ page }) => {
  const backend = new Backend();
  backend.goals = [goal({ status: "DRAFT", confirmed_version: null })];
  await open(page, backend);
  await go(page, "目標與任務");
  await useToken(page);
  await page.getByRole("button", { name: "整理使用手冊" }).click();
  await expect(page.getByTestId("goal-status").locator('[data-code="DRAFT"]').first()).toBeVisible();
  backend.refuse = { "/tasks": { status: 409, detail: "TASK_LIMIT_REACHED: 500" } };
  await page.getByTestId("new-task").locator("input[name=task-title]").fill("檢查首頁");
  await page.getByTestId("new-task").getByRole("button", { name: "新增任務" }).click();
  let release = (): void => undefined;
  const held = new Promise<void>((resolve) => { release = resolve; });
  const old = backend.page();
  await page.route(new RegExp(`/goals/${goalId}$`), async (route) => { await held; await route.fulfill({ json: old }); });
  await page.getByRole("button", { name: "再試一次" }).click();
  page.once("dialog", (dialog) => void dialog.accept());
  await page.getByRole("button", { name: "確認目標" }).click();
  await expect(page.getByTestId("goal-status").locator('[data-code="ACTIVE"]').first()).toBeVisible();
  const answered = page.waitForResponse(new RegExp(`/goals/${goalId}$`));
  release();
  await answered;
  await page.waitForTimeout(200);
  await expect(page.getByTestId("goal-status").locator('[data-code="ACTIVE"]').first()).toBeVisible();
});

test("each decision leads to the place that may make it", async ({ page }) => {
  const backend = new Backend();
  await open(page, backend);
  await go(page, "待我決定");
  await useToken(page);
  const item = (where: string) => page.locator(`[data-testid=decision][data-where=${where}]`);
  await expect(item("SECURITY_KEY").getByTestId("key-blocked")).toHaveAttribute("data-block", "PAIR");  // the control token accepts nothing
  await expect(item("SECURITY_KEY").getByRole("button", { name: /接受|拒絕/ })).toHaveCount(0);
  await expect(item("TERMINAL")).toContainText("pados factory decide 20261223-0a1b2c3d abc RETRY");
  await expect(item("TERMINAL").getByRole("button")).toHaveCount(0);
  await expect(item("TERMINAL").getByTestId("decision-origin")).toContainText("GitHub issue");
  await expect(page.getByTestId("decision-origin")).toHaveCount(1);  // only the one whose plan came from an issue
  page.once("dialog", (dialog) => void dialog.dismiss());
  await item("CONTROL_CENTER").getByRole("button", { name: "核准", exact: true }).click();
  expect(backend.sent).toHaveLength(0);
  page.once("dialog", (dialog) => void dialog.accept());
  await item("CONTROL_CENTER").getByRole("button", { name: "核准", exact: true }).click();
  await expect.poll(() => backend.sent.length).toBe(1);
  expect(backend.sent[0].path).toBe(`/control/approvals/${approvalId}/approve`);
});

test("the monitor and recovery show the state, the cause and only the offered actions", async ({ page }) => {
  const backend = new Backend();
  await open(page, backend);
  await go(page, "執行監看");
  await useToken(page);
  const live = page.getByTestId("run");
  await expect(live).toContainText("0:01:15");
  await expect(live).toContainText("2. 檢查附錄 (1 / 3)");
  await expect(live.getByRole("button", { name: "繼續執行" })).toHaveCount(0);
  await live.getByRole("button", { name: "執行下一步" }).click();
  await expect.poll(() => backend.sent.at(-1)?.path).toBe(`/control/loops/${loopId}/step`);
  await expect(page.getByTestId("factory-run").getByRole("button")).toHaveCount(0);
  await expect(page.getByTestId("factory-run").getByRole("link")).toHaveAttribute("href", "#/factory?run=20261223-0a1b2c3d");

  await go(page, "問題與復原");
  const problem = page.getByTestId("recovery-item");
  await expect(problem).toContainText("COMMAND_FAILED");
  await expect(problem).toContainText("排除原因後繼續執行");
  await problem.getByRole("button", { name: "繼續執行" }).click();
  await expect.poll(() => backend.sent.at(-1)?.path).toBe(`/control/loops/${loopId}/resume`);
  backend.refuse = { "/control/recovery": { status: 503, detail: "DATABASE_UNAVAILABLE" } };
  await page.getByRole("button", { name: "重新整理" }).click();
  await expect(page.getByRole("alert")).toContainText("DATABASE_UNAVAILABLE");
  backend.refuse = {};
  await page.getByRole("button", { name: "再試一次" }).click();
  await expect(problem).toBeVisible();
});

test("settings show the source, save with the revision, say that a restart is needed; language and theme are kept", async ({ page }) => {
  const backend = new Backend();
  await open(page, backend);
  await go(page, "設定");
  await useToken(page);
  await expect(page.getByTestId("setting-PADOS_DB_PASSWORD")).toContainText("已設定");
  const row = page.getByTestId("setting-PADOS_APPROVAL_TTL_SECONDS");
  await expect(row).toContainText("預設值");
  await row.getByRole("button", { name: /變更/ }).click();
  await row.locator("input[name=setting-value]").fill("3600");
  await row.getByRole("button", { name: "儲存" }).click();
  await expect(page.getByTestId("restart-required")).toBeVisible();
  await expect(row).toContainText("重新啟動後：3600");
  expect(backend.sent.at(-1)).toMatchObject({ method: "PUT", body: { value: "3600", expected_revision: 0 } });

  await page.locator("select[name=theme]").selectOption("light");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await page.locator("select[name=language]").selectOption("en");
  await expect(page.getByRole("heading", { level: 1, name: "Settings" })).toBeVisible();
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await expect(page.locator("html")).toHaveAttribute("lang", "en");
  const stored = await page.evaluate(() => JSON.stringify({ ...localStorage }) + JSON.stringify({ ...sessionStorage }));
  expect(stored).not.toContain("synthetic-control-value");
});

test("the map is walked by keyboard, zoomed, moved, and adds a task and a dependency", async ({ page }) => {
  const backend = new Backend();
  backend.mapTasks = [task("t1", "檢查首頁"), task("t2", "檢查附錄")];
  await open(page, backend);
  await go(page, "工作心智圖 (Work Map)");
  await useToken(page);
  const canvas = page.getByTestId("work-map-canvas");
  const node = (id: string) => canvas.locator(`[data-node-id="${id}"] .map-node-main`);
  await node(`workgoal:${goalId}`).click();
  await page.keyboard.press("ArrowRight");
  await expect(node("worktask:t1")).toBeFocused();
  await page.keyboard.press("ArrowDown");
  await expect(node("worktask:t2")).toHaveAttribute("aria-pressed", "true");
  await page.keyboard.press("+");
  await expect(page.getByTestId("map-zoom")).toHaveText("125%");

  await page.getByRole("button", { name: "等待另一個任務…" }).click();
  const before = backend.sent.length;
  await node("worktask:t2").focus();
  await page.keyboard.press("ArrowUp");  // walking there chooses nothing; Enter does
  await expect(node("worktask:t1")).toBeFocused();
  expect(backend.sent.length).toBe(before);
  await page.keyboard.press("Enter");
  await expect.poll(() => backend.sent.at(-1)?.body).toEqual({ depends_on_id: "t1" });
  await node("worktask:t2").click();
  expect(backend.sent.at(-1)?.path).toContain("/tasks/t2/dependencies");
  await page.getByRole("button", { name: "新增子任務" }).click();
  await page.getByTestId("new-task").locator("input[name=task-title]").fill("檢查圖片");
  await page.getByTestId("new-task").getByRole("button", { name: "新增任務" }).click();
  await expect.poll(() => backend.sent.at(-1)?.body.parent_id).toBe("t2");
  await page.getByRole("button", { name: "清單", exact: true }).click();
  await expect(page.getByTestId("work-map-list").getByRole("treeitem")).toHaveCount(4);
  await page.getByRole("button", { name: "開啟", exact: true }).click();
  await expect(page.getByRole("heading", { level: 1, name: "目標與任務" })).toBeVisible();
});

test("a map of 5,000 tasks draws a bounded number of nodes and stays quick", async ({ page }, info) => {
  const backend = new Backend();
  backend.mapTasks = Array.from({ length: 5000 }, (_, n) => task(`t${n}`, `任務 ${n}`, { parent_id: n % 10 ? `t${n - (n % 10)}` : null, depends_on: n % 10 > 1 ? [`t${n - 1}`] : [] }));
  await open(page, backend);
  await go(page, "工作心智圖 (Work Map)");
  await useToken(page);
  const canvas = page.getByTestId("work-map-canvas");
  await expect(canvas).toBeVisible();
  const started = Date.now();
  await page.getByRole("button", { name: "全部展開" }).click();
  await expect(canvas).toHaveAttribute("data-bounded", "true");
  const expandMs = Date.now() - started;
  const nodes = canvas.locator(".map-node");
  const top = await nodes.count();
  await canvas.evaluate((box) => { box.scrollTop = box.scrollHeight; });
  await expect(canvas.locator('[data-node-id="worktask:t4999"]')).toBeVisible();
  const bottom = await nodes.count();
  info.annotations.push({ type: "measured", description: `5000 tasks: expand ${expandMs} ms, ${top} nodes drawn at the top, ${bottom} at the bottom` });
  console.info(info.annotations.at(-1)?.description);
  expect(Math.max(top, bottom)).toBeLessThan(300);
});

test("at 390 px the menu opens and closes, and no page is wider than the screen", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const backend = new Backend();
  backend.goals = [goal()];
  backend.tasks = [task("t1", "檢查首頁"), task("t2", "一個標題很長很長很長很長很長很長很長很長很長很長很長的任務")];
  backend.mapTasks = backend.tasks;
  await open(page, backend);
  const menu = page.locator(".nav-menu");
  await expect(navigation(page)).toHaveCount(0);
  for (const [index, name] of ["目標與任務", "待我決定", "執行監看", "問題與復原", "設定", "工作心智圖 (Work Map)"].entries()) {
    await menu.click();
    await expect(menu).toHaveAttribute("aria-expanded", "true");
    await go(page, name);
    await expect(menu).toContainText(name);
    await expect(navigation(page)).toHaveCount(0);
    if (index === 0) { await useToken(page); await page.getByRole("button", { name: "整理使用手冊" }).click(); await page.locator('[data-task="檢查首頁"] .map-row-main').click(); }
    await page.waitForLoadState("networkidle");
    const wide = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(wide, name).toBeLessThanOrEqual(0);
  }
});

test("a changed goal or task is a new request, and an unchanged one sent again is the same", async ({ page }) => {
  const backend = new Backend();
  await open(page, backend);
  await go(page, "目標與任務");
  await useToken(page);
  const keys = () => backend.sent.map((item) => item.body.idempotency_key);
  const goalForm = page.getByTestId("new-goal");
  await goalForm.locator("input[name=objective]").fill("整理使用手冊");
  await goalForm.locator("textarea[name=outcomes]").fill("沒有壞連結");
  await goalForm.locator("textarea[name=criteria]").fill("每個連結都能開啟");
  await expect(goalForm.getByRole("button", { name: "建立目標" })).toBeEnabled();
  backend.refuse = { "/goals": { status: 503, detail: "DATABASE_UNAVAILABLE" } };  // the server may have saved it all the same
  const create = goalForm.getByRole("button", { name: "建立目標" });
  for (const count of [1, 2]) { await create.click(); await expect.poll(() => backend.sent.length).toBe(count); await expect(create).toBeEnabled(); }
  expect(keys()[1]).toBe(keys()[0]);
  await goalForm.locator("input[name=objective]").fill("整理安裝手冊");
  backend.refuse = {};
  await create.click();
  await expect(page.getByTestId("goal-status")).toBeVisible();
  expect(keys()[2]).not.toBe(keys()[1]);

  backend.sent = [];
  const add = async (title: string): Promise<void> => {
    const before = backend.sent.length;
    const taskForm = page.getByTestId("new-task");
    await taskForm.locator("input[name=task-title]").fill(title);
    await taskForm.getByRole("button", { name: "新增任務" }).click();
    await expect.poll(() => backend.sent.length).toBe(before + 1);
    await expect(taskForm.locator("input[name=task-title]")).toBeEnabled();
  };
  backend.refuse = { "/tasks": { status: 409, detail: "IDEMPOTENCY_CONFLICT" } };
  await add("檢查首頁");
  await add("檢查首頁");
  await add("檢查附錄");
  backend.refuse = {};
  await add("檢查附錄");
  await expect(page.locator('[data-task="檢查附錄"]')).toHaveCount(1);
  await add("檢查附錄");  // a second task with the same words is a new one
  const [first, again, edited, resent, second] = keys();
  expect(again).toBe(first);
  expect(edited).not.toBe(first);
  expect(resent).toBe(edited);
  expect(second).not.toBe(resent);
});

test("recovery keeps an undecidable factory run apart from the problems and says when the list is shortened", async ({ page }) => {
  const backend = new Backend();
  await open(page, backend);
  const unfinished = { kind: "FACTORY", id: "20261223-0a1b2c3d", project_id: null, objective: "Tidy the parser", status: "STOPPED_OR_WORKING", severity: "UNKNOWN", code: "STOPPED_OR_WORKING",
    advice: "FACTORY_TERMINAL", command: "pados factory run 20261223-0a1b2c3d", actions: [] };
  await page.route("**/control/recovery", (route) => route.fulfill({ json: { truncated: true, recent_days: 14, items: [unfinished] } }));
  await go(page, "問題與復原");
  await useToken(page);
  await expect(page.getByTestId("recovery-list")).toContainText("未解決的問題（0）");
  await expect(page.getByTestId("recovery-list")).toContainText("沒有未解決的問題。");
  await expect(page.getByTestId("recovery-truncated")).toBeVisible();
  const card = page.getByTestId("recovery-unknown").getByTestId("recovery-item");
  await expect(card).toContainText("未結束，狀態不明");
  await expect(card).not.toContainText("被擋住");
  await expect(card).toContainText("pados factory run 20261223-0a1b2c3d");
});
