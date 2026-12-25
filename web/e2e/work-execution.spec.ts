// SPDX-License-Identifier: AGPL-3.0-only
// A request opened by its id, a started run that the server steps while the page only looks, forms drawn from the
// server's schema, files of a run, and closing a goal by hand. Synthetic answers only; nothing leaves the browser.
import { expect, test, type Page, type Request, type Route } from "@playwright/test";
import { answerWork, requestId, requestRun } from "./work-fixtures";

const projectId = "11111111-1111-4111-8111-111111111111";
const loopId = "22222222-2222-4222-8222-222222222222";
const goalId = "33333333-3333-4333-8333-333333333333";
const jobId = "44444444-4444-4444-8444-444444444444";
// A hostile chart: the script and the outside picture must do nothing.
const CHART = '<svg xmlns="http://www.w3.org/2000/svg" width="80" height="40"><script>window.top.document.title = "ran"</script><image href="http://127.0.0.1:9/x.png" width="1" height="1"/><rect width="80" height="40" fill="#257de0"/></svg>';
type Row = Record<string, unknown>;

class Server {
  writes: Request[] = [];
  request: Row = requestRun({ project_id: projectId });
  loopStatus = "RUNNING";
  drives = true;
  looks = 0;
  progress = { tasks: 2, tasks_done: 1, tasks_failed: 0, results_accepted: 0, results_waiting: 0, runs_open: 0 };
  goalStatus = "ACTIVE";
  recovery: Row[] = [];
  runs: Row[] = [];
  closed = false;
  files = ["8d-report.md"];

  loop(): Row {
    return { id: loopId, project_id: projectId, status: this.loopStatus, current_iteration: 1, max_iterations: 4, request_id: requestId, active_plan_id: "plan-1", approval_id: "a-work" };
  }

  goalPage(): Row {
    const goal = { id: goalId, project_id: projectId, version_id: goalId, version: 1, status: this.goalStatus, content_hash: "a".repeat(64), closed: this.goalStatus !== "ACTIVE", confirmed_version: 1,
      objective: "整理使用手冊", desired_outcomes: ["沒有壞連結"], success_criteria: ["每個連結都能開啟"], constraints: [], versions: [] };
    return { goal, schedule: { start_date: null, due_date: null, revision: 0 }, milestones: [], links: [], tasks: [], archived_tasks: [], plans: [], model_ready: null, history: [], progress: this.progress, preview: { steps: [], left_out: [], digest: "d", can_submit: false, refusal: "PLAN_HAS_NO_STEPS", differs_from_plan: null } };
  }

  read(path: string): unknown {
    if (path === `/control/loops/${loopId}`) this.looks += 1;
    const work = { project: { id: projectId, name: "Synthetic" }, work_requests: [{ id: requestId, title: "Check the docs links", status: "READY", created_at: "2026-12-24T01:00:00Z" }], approvals: [], goals: [],
      plans: [{ id: "plan-1", task_goal_id: "g", status: "ACTIVE", steps: [{ sequence: 1, title: "8D", required_capability: "RUN_STATIC_ANALYSIS", command_id: "kind_eight_d_report", risk_level: "LOW", status: "PASSED" }] }],
      loops: [], candidates: [], events: [], step_up: {} };
    const answers: Record<string, unknown> = {
      [`/control/loops/${loopId}`]: { loop: this.loop(), driver: { drives: this.drives, state: this.drives ? "WAITING" : null, code: null } }, [`/control/loops/${loopId}/events`]: { events: [{ event_type: "LOOP_STARTED" }, ...(this.closed ? [{ event_type: "RUN_CLOSED_FILES_KEPT" }, { event_type: "LOOP_CANCELLED" }] : [])] },
      [`/control/loops/${loopId}/iterations`]: { iterations: [{ id: "i", iteration_number: 1, job_id: jobId, status: "DECIDED" }] }, [`/control/jobs/${jobId}/artifacts`]: { artifacts: [] },
      [`/control/jobs/${jobId}/outputs`]: { outputs: this.files.map((name) => ({ name, sha256: "c".repeat(64) })) }, [`/control/projects/${projectId}/work`]: work,
      [`/control/projects/${projectId}/documents`]: { documents: [], writable: true, truncated: false }, [`/control/projects/${projectId}/context-summary`]: { context: { memory_counts: [] } },
      [`/control/projects/${projectId}/messages`]: { messages: [] }, [`/control/projects/${projectId}/goals`]: { goals: [(this.goalPage().goal)] }, [`/control/projects/${projectId}/goals/${goalId}`]: this.goalPage(),
      "/control/runs": { loops: this.runs, jobs: [], truncated: false, silent_after_seconds: 600 }, "/control/factory-runs": { runs: [], truncated: false },
      [`/control/loops/${loopId}/memories`]: { project_id: projectId, used: [{ step: "8D", iteration: 1, search: { mode: "KEYWORD", reason: "MODEL_DIR_MISSING" }, memories: [{ title: "連結規則", memory_id: "m-1", by: "WORDS" }] }],
        offered: { memory_id: "m-2", title: "已接受：8D", content_summary: "8D 報告完成", evidence_ref: `task-loop:${loopId}`, result_ref: null, authority_state: "CANDIDATE" } },
      "/control/recovery": { truncated: false, recent_days: 14, items: this.recovery }, "/control/decisions": { items: [], truncated: false },
    };
    return answers[path] ?? {};
  }

  async answer(route: Route): Promise<void> {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith("/8d-report.md")) return route.fulfill({ body: "# 8D 報告\n\nD1 團隊\n\n| 欄 | 平均 |\n| --- | --- |\n| \\<溫度\\> | 180.3 |\n", headers: { "Content-Type": "text/markdown; charset=utf-8", "X-PADOS-SHA256": "c".repeat(64) } });
    if (path.endsWith("/chart-01.svg")) return route.fulfill({ body: CHART, headers: { "Content-Type": "image/svg+xml", "X-PADOS-SHA256": "c".repeat(64) } });
    if (path.endsWith("/document.docx")) return route.fulfill({ body: Buffer.from("PK"), headers: { "Content-Type": "application/octet-stream" } });
    if (path.startsWith(`/control/work-requests/${requestId}`)) {
      if (path.endsWith("/start")) this.request = requestRun({ project_id: projectId, state: "STARTED", loop_id: loopId, loop_status: "RUNNING" });
      if (path.endsWith("/plan")) this.request = requestRun({ project_id: projectId });
      if (request.method() === "POST") this.writes.push(request);
      return route.fulfill({ json: { run: this.request } });
    }
    if (request.method() === "GET") return route.fulfill({ json: this.read(path) });
    this.writes.push(request);
    if (path.endsWith("/close")) { this.closed = true; this.loopStatus = "CANCELLED"; }
    if (path.endsWith("/achieve")) this.goalStatus = String((request.postDataJSON() as Row).outcome);
    return route.fulfill({ json: path.includes("/goals/") ? this.goalPage() : { approval: { id: "a-work", status: "APPROVED", version: 2 } } });
  }

  paths(): string[] {
    return this.writes.map((request) => new URL(request.url()).pathname);
  }
}

async function open(page: Page, server: Server, name: string): Promise<void> {
  await page.route("**/api/**", (route) => route.fulfill({ json: {} }));
  await page.route("**/api/projects", (route) => route.fulfill({ json: { projects: [] } }));
  await page.route("**/api/mission-control", (route) => route.fulfill({ json: { projects: [], system_health: { checks: [], state: "ready" } } }));
  await page.route(/\/control\//, (route) => server.answer(route));
  await answerWork(page, projectId, server.writes);
  await page.unroute(`**/control/work-requests/${requestId}/run`);
  await page.goto("/operator.html");
  await page.getByRole("button", { name: "Control Center" }).click();
  await page.getByRole("navigation", { name: "控制中心導覽" }).getByRole("button", { name, exact: true }).click();
  await page.locator("input[name=control-token]").fill("synthetic-control-value");
  await page.getByRole("button", { name: "使用 token" }).click();
}

async function openRequest(page: Page): Promise<void> {
  await page.getByRole("button", { name: /Synthetic/ }).first().click();
  await page.getByTestId("project-requests").getByRole("button", { name: "開啟需求" }).click();
}

test("a request is opened from its project, approved and started; the page then only looks", async ({ page }) => {
  const server = new Server();
  await open(page, server, "專案 Projects");
  await openRequest(page);
  await expect(page.getByTestId("work-plan")).toContainText("markdown_reference_check");
  await page.getByRole("button", { name: "核准", exact: true }).click();
  await expect(page.getByTestId("loop-status").locator("[data-code]")).toHaveAttribute("data-code", "RUNNING");
  await expect(page.getByTestId("run-driver")).toContainText("您可以關閉此頁");
  expect(server.paths()).toEqual(["/control/approvals/a-work/approve", `/control/work-requests/${requestId}/start`]);
  const seen = server.looks;
  await expect.poll(() => server.looks, { timeout: 10_000 }).toBeGreaterThan(seen + 1);
  expect(server.paths().filter((path) => path.endsWith("/step"))).toEqual([]);
  server.loopStatus = "COMPLETED";
  await expect(page.getByTestId("loop-status").locator("[data-code]")).toHaveAttribute("data-code", "COMPLETED", { timeout: 10_000 });
  await page.getByTestId("run-output").getByRole("button", { name: "檢視 8d-report.md" }).click();
  await expect(page.getByTestId("file-viewer").getByTestId("markdown-preview")).toContainText("D1 團隊");
  await expect(page.getByTestId("run-memories")).toContainText("連結規則");
  await expect(page.getByTestId("run-memory-way")).toHaveText("只依文字尋找記憶。 尚未安裝模型。");
  const offer = page.getByTestId("memory-offer");  // a candidate with its evidence, and a way to the page that decides
  await expect(offer).toContainText(`task-loop:${loopId}`);
  await expect(offer.getByRole("link")).toHaveAttribute("href", `#/memory?project=${projectId}`);
  await expect(offer.getByRole("button")).toHaveCount(0);
});

test("a report with a table, a chart and an Office file of a run, on a phone", async ({ page }) => {
  const server = new Server();
  server.files = ["8d-report.md", "chart-01.svg", "document.docx"];
  server.loopStatus = "COMPLETED";
  server.request = requestRun({ project_id: projectId, state: "STARTED", loop_id: loopId, loop_status: "COMPLETED" });
  await open(page, server, "專案 Projects");
  await openRequest(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole("button", { name: "檢視 8d-report.md" }).click();
  const viewer = page.getByTestId("file-viewer");
  await expect(viewer.getByRole("columnheader", { name: "平均" })).toBeVisible();
  await expect(viewer.getByRole("cell", { name: "<溫度>" })).toBeVisible();
  await viewer.getByRole("button", { name: "關閉" }).click();
  const title = await page.title();
  await page.getByRole("button", { name: "檢視 chart-01.svg" }).click();
  const chart = viewer.getByRole("img", { name: "chart-01.svg" });
  await expect.poll(() => chart.evaluate((image: HTMLImageElement) => image.naturalWidth)).toBe(80);
  await expect(chart).toHaveAttribute("src", /^data:image\/svg\+xml/);
  expect(await page.title()).toBe(title);
  await viewer.getByRole("button", { name: "關閉" }).click();
  await expect(page.getByRole("button", { name: "檢視 document.docx" })).toHaveCount(0);
  const saved = page.waitForEvent("download");
  await page.getByRole("button", { name: "儲存檔案 document.docx" }).click();
  expect((await saved).suggestedFilename()).toBe("document.docx");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test("a run with a remark is closed after it was seen, keeps its files and is not called a success", async ({ page }) => {
  const server = new Server();
  server.loopStatus = "WAITING_HUMAN";
  server.request = requestRun({ project_id: projectId, state: "STARTED", loop_id: loopId, loop_status: "WAITING_HUMAN" });
  await open(page, server, "專案 Projects");
  await openRequest(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.getByTestId("run-outputs")).toContainText("不算成功");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.getByRole("button", { name: "我已看過，結束並保留檔案" }).click();
  await expect(page.getByTestId("work-run")).toContainText("這次執行不算完成");
  await expect(page.getByTestId("loop-status").locator("[data-code]")).toHaveAttribute("data-code", "CANCELLED");
  expect(server.paths()).toEqual([`/control/loops/${loopId}/close`]);
  await expect(page.getByRole("button", { name: "儲存檔案 8d-report.md" })).toBeEnabled();
  await expect(page.getByRole("button", { name: "我已看過，結束並保留檔案" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "提交候選結果" })).toHaveCount(0);
});

test("a pasted table and a number go to the server, and a refusal names the cell", async ({ page }) => {
  const server = new Server();
  await open(page, server, "工作需求 → 執行");
  await page.setViewportSize({ width: 390, height: 844 });
  await page.locator("select[name=project]").selectOption(projectId);
  await page.locator("select[name=work-kind]").selectOption("FCM_SIMULATION");
  const plan = page.getByRole("button", { name: "產生計畫", exact: true });
  await page.locator("textarea[name=input-table]").fill("\tA\tB\nA\t0\t0.5\nB\t\t0");
  await page.locator("input[name=input-rounds]").fill("5000");
  await expect(plan).toBeDisabled();
  await page.locator("input[name=input-rounds]").fill("50");
  await page.unroute("**/control/projects/*/work-requests");
  await page.route("**/control/projects/*/work-requests", (route) => { server.writes.push(route.request()); return route.fulfill({ status: 422, json: { detail: "TABLE_VALUE_MISSING: B3" } }); });
  await plan.click();
  await expect(page.getByText("有儲存格是空的。", { exact: false })).toBeVisible();
  await expect(page.getByTestId("refusal-detail")).toHaveText("B3");
  expect(server.writes[0].postDataJSON()).toMatchObject({ work_kind: "FCM_SIMULATION", inputs: { rounds: "50", table: "\tA\tB\nA\t0\t0.5\nB\t\t0" } });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test("two versions of one document are compared; only versions that are still there are offered", async ({ page }) => {
  const server = new Server();
  const version = (ordinal: number, format = "DXF") => ({ id: `v${ordinal}`, ordinal, format, text_status: "READY" });
  const plate = { id: "d-1", title: "底板", version_count: 3, latest_version: version(4) };
  await open(page, server, "工作需求 → 執行");
  await page.route("**/knowledge/documents?*", (route) => route.fulfill({ json: { documents: [plate], total: 1 } }));
  await page.route("**/knowledge/documents/d-1", (route) => route.fulfill({ json: { document: { ...plate, versions: [version(4), version(3, "PDF"), version(1)] } } }));
  await page.locator("select[name=project]").selectOption(projectId);
  await page.locator("select[name=work-kind]").selectOption("DRAWING_COMPARE");
  for (const name of ["before", "after"]) await page.getByTestId(`input-${name}`).getByRole("checkbox").check();
  const before = page.getByTestId("input-before").getByRole("combobox", { name: "「底板」的版本" });
  await expect(before.getByRole("option")).toHaveText(["第 4 版", "第 1 版"]);
  await before.selectOption("1");
  await expect(page.getByTestId("input-before")).toContainText("已有較新的第 4 版");
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.getByLabel("標題", { exact: true }).fill("比較底板");
  await page.getByRole("button", { name: "產生計畫", exact: true }).click();
  await expect.poll(() => server.writes.length).toBe(1);
  expect(server.writes[0].postDataJSON()).toMatchObject({ inputs: { before: [{ document_id: "d-1", version: 1 }], after: [{ document_id: "d-1", version: 4 }] } });
});

test("an open page steps the run only when the server says that it does not", async ({ page }) => {
  const server = new Server();
  server.drives = false;
  server.request = requestRun({ project_id: projectId, state: "STARTED", loop_id: loopId, loop_status: "RUNNING" });
  await open(page, server, "專案 Projects");
  await openRequest(page);
  await expect(page.getByTestId("run-driver")).toContainText("只有在此頁開啟時");
  await expect.poll(() => server.paths().filter((path) => path === `/control/loops/${loopId}/step`).length).toBeGreaterThan(0);
});

for (const [ended, label] of [["COMPLETED", "已經完成"], ["RUNNING", "仍在執行"]] as const) {
  test(`a cancel that the server refuses shows the state of the run as it is now (${label})`, async ({ page }) => {
    const server = new Server();
    server.request = requestRun({ project_id: projectId, state: "STARTED", loop_id: loopId, loop_status: "RUNNING" });
    await open(page, server, "專案 Projects");
    await page.route(`**/control/loops/${loopId}/cancel`, (route) => {
      server.loopStatus = ended; // the server ended the run in the moment of the click
      return route.fulfill({ status: 409, json: { detail: "LOOP_TRANSITION_REFUSED", error: { code: "LOOP_TRANSITION_REFUSED", retryable: false } } });
    });
    await openRequest(page);
    const run = page.getByTestId("work-run");
    await run.getByRole("button", { name: "取消", exact: true }).click();
    if (ended === "COMPLETED") {
      await expect(run.getByTestId("run-moved")).toBeVisible({ timeout: 5_000 });
      await expect(run.getByRole("alert")).toHaveCount(0);
    } else await expect(run.getByRole("alert")).toContainText("目前的執行狀態不允許這個操作。"); // nothing moved: the refusal is the news
    await expect(page.getByTestId("loop-status").locator("[data-code]")).toHaveAttribute("data-code", ended);
  });
}

test("an approved request that nobody started is found in recovery and started there", async ({ page }) => {
  const server = new Server();
  server.request = requestRun({ project_id: projectId, state: "APPROVED" });
  server.recovery = [{ kind: "REQUEST", id: requestId, request_id: requestId, project_id: projectId, project_name: "Synthetic", objective: "Check the docs links", status: "APPROVED", goal_id: null, severity: "WAITING",
    code: "APPROVED_NOT_STARTED", advice: "START_REQUEST", actions: [], step: null, last_activity_at: "2026-12-24T01:00:00Z" }];
  await open(page, server, "問題與復原");
  await expect(page.getByText("已核准，但沒有人開始執行。")).toBeVisible();
  await page.getByRole("button", { name: "開啟需求" }).click();
  await page.getByRole("button", { name: "開始執行", exact: true }).click();
  await expect(page.getByTestId("loop-status").locator("[data-code]")).toHaveAttribute("data-code", "RUNNING");
  expect(server.paths()).toEqual([`/control/work-requests/${requestId}/start`]);  // no second approval was asked for
});

test("the monitor opens the request of a run that was made but never started", async ({ page }) => {
  const server = new Server();
  server.request = requestRun({ project_id: projectId, state: "STARTED", loop_id: loopId, loop_status: "READY" });
  server.runs = [{ kind: "LOOP", id: loopId, request_id: requestId, project_id: projectId, project_name: "Synthetic", objective: "Check the docs links", status: "READY", goal_id: null, step: null, steps_total: 1, steps_passed: 0,
    elapsed_seconds: 0, last_activity_at: "2026-12-24T01:00:00Z", job_id: null, job_status: null, worker_type: null, stale: false, finished: false, code: null, reason: null, actions: [] }];
  await open(page, server, "執行監看");
  await page.getByTestId("run").getByRole("button", { name: "開啟需求" }).click();
  await page.getByRole("button", { name: "開始執行", exact: true }).click();
  await expect(page.getByTestId("loop-status").locator("[data-code]")).toHaveAttribute("data-code", "RUNNING");
  expect(server.paths()).toEqual([`/control/work-requests/${requestId}/start`]);
});

test("an expired approval is asked for again, never given", async ({ page }) => {
  const server = new Server();
  server.request = requestRun({ project_id: projectId, state: "APPROVAL_EXPIRED" });
  await open(page, server, "專案 Projects");
  await openRequest(page);
  await expect(page.getByRole("button", { name: "核准", exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: "重新請求核准" }).click();
  await expect(page.getByRole("button", { name: "核准", exact: true })).toBeVisible();
  expect(server.paths()).toEqual([`/control/work-requests/${requestId}/plan`]);
});

test("a form from the server's schema sends typed rows and fits a phone", async ({ page }) => {
  const server = new Server();
  await open(page, server, "工作需求 → 執行");
  await page.setViewportSize({ width: 390, height: 844 });
  await page.locator("select[name=project]").selectOption(projectId);
  await expect(page.locator("select[name=work-kind] option[value=SUMMARIZE]")).toHaveAttribute("disabled", "");
  await page.locator("select[name=work-kind]").selectOption("EIGHT_D_REPORT");
  const plan = page.getByRole("button", { name: "產生計畫", exact: true });
  await expect(plan).toBeDisabled();
  await page.locator("input[name=facts-0-fact]").fill("王小明負責");
  await page.getByRole("button", { name: "新增一列" }).click();
  await page.locator("select[name=facts-1-section]").selectOption("D2");
  await page.locator("input[name=facts-1-fact]").fill("外殼有刮痕");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await plan.click();
  await expect(page.getByTestId("work-plan")).toBeVisible();
  expect(server.writes[0].postDataJSON()).toMatchObject({ work_kind: "EIGHT_D_REPORT", title: "8D 報告",
    inputs: { facts: [{ section: "D1", fact: "王小明負責" }, { section: "D2", fact: "外殼有刮痕" }], language: "zh" } });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test("a question to a language server is asked on a phone, and a missing server is said in words", async ({ page }) => {
  const server = new Server();
  await open(page, server, "工作需求 → 執行");
  await page.setViewportSize({ width: 390, height: 844 });
  await page.locator("select[name=project]").selectOption(projectId);
  await expect(page.locator("select[name=work-kind] option[value=CODE_PROBLEMS]")).toHaveAttribute("disabled", "");
  const missing = page.getByTestId("kind-refusal").filter({ hasText: "列出語言伺服器回報的程式問題" });
  await expect(missing).toContainText("npm install -g pyright");
  await expect(missing).not.toContainText("LANGUAGE_SERVERS_NONE");
  await page.locator("select[name=work-kind]").selectOption("CODE_NAME_PLACES");
  await page.getByLabel("檔案", { exact: true }).fill("src/a.py");
  await page.getByLabel("行號", { exact: true }).fill("12");
  const plan = page.getByRole("button", { name: "產生計畫", exact: true });
  await expect(plan).toBeDisabled();
  await page.getByLabel("這一行中的名稱", { exact: true }).fill("safe_path");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await plan.click();
  await expect(page.getByTestId("work-plan")).toBeVisible();
  expect(server.writes[0].postDataJSON()).toMatchObject({ work_kind: "CODE_NAME_PLACES", inputs: { server: "pyright", file: "src/a.py", line: "12", name: "safe_path" } });
});

test("a person closes a goal after seeing what is still open", async ({ page }) => {
  const server = new Server();
  await open(page, server, "目標與任務");
  await page.getByRole("button", { name: /整理使用手冊/ }).first().click();
  await expect(page.getByTestId("goal-progress")).toContainText("任務完成 1 / 2");
  await page.getByRole("button", { name: "標記為達成" }).click();
  const form = page.getByTestId("achieve-form");
  await expect(form).toContainText("每個連結都能開啟");
  await expect(form.getByRole("button", { name: "結束目標" })).toBeDisabled();
  await form.locator("input[name=open-work-seen]").check();
  await form.locator("select[name=outcome]").selectOption("PARTIALLY_ACHIEVED");
  await form.getByRole("button", { name: "結束目標" }).click();
  await expect(page.getByTestId("goal-status").locator("[data-code]")).toHaveAttribute("data-code", "PARTIALLY_ACHIEVED");
  await expect(page.getByRole("button", { name: "標記為達成" })).toHaveCount(0);
  expect(server.writes[0].postDataJSON()).toEqual({ expected_hash: "a".repeat(64), outcome: "PARTIALLY_ACHIEVED", note: "", open_work_seen: true });
});
