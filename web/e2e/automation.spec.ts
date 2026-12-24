import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test, expect, type Page, type Route } from "@playwright/test";

// Mocked API: the schedules and research pages. When something is due, the approvals, the budget and the citations are proven
// on PostgreSQL and by scripts/dogfood/research_schedule_e2e.py.
const projectId = "325f8168-efec-4818-99ac-b00a03d6accd";
const goalId = "aaaaaaaa-0000-4000-8000-000000000001";
type Row = Record<string, unknown>;
type Sent = { path: string; body: Row };

const label = (zh: string): Row => ({ zh, en: zh });
const field = (name: string, kind: string, change: Row = {}): Row => ({ name, kind, label: label(name), maximum: 9, help: null, required: true, formats: [], choices: [], columns: [], ...change });
const column = (name: string, choices: string[] = []): Row => ({ name, label: label(name), maximum: 400, required: true, choices: choices.map((value) => ({ value, label: label(value) })) });
const documents = [{ document_id: "d1", version: 1, title: "堆肥筆記.md" }];
const kind = (id: string, zh: string, inputs: Row[]): Row => ({ id, version: "1", label: label(zh), help: label(zh), runs: "TOOL", acceptable: true, inputs, outputs: [], refusal: null });
const kinds = [kind("SIMPLE", "簡單檢查", []), kind("RESEARCH_REPORT", "研究報告", [field("question", "TEXT"),
  field("hypotheses", "TABLE", { columns: [column("key", ["H1", "H2"]), column("statement")] }), field("enough_quotes", "CHOICE", { choices: [{ value: "2", label: label("2") }] }),
  field("budget_steps", "CHOICE", { choices: [{ value: "10", label: label("10") }] }), field("evidence", "TABLE", { required: false, columns: [column("hypothesis", ["H1", "H2"]), column("document", ["D1", "D2"]), column("quote"), column("stance", ["OPEN", "FOR", "AGAINST"])] }),
  field("language", "CHOICE", { choices: [{ value: "zh", label: label("zh") }, { value: "en", label: label("en") }] })])];

const run = (state: string, change: Row = {}): Row => ({ id: `run-${state}`, due_at: "2027-01-04T00:00:00Z", document_version: null, state, code: null, missed: 0, request_id: "r1", approved: null, created_at: "2027-01-04T00:00:01Z", settled_at: null,
  expires_at: state === "ASKED" ? "2027-01-05T00:00:01Z" : null, loop_id: null, loop_status: null, ...change });
const schedule = (id: string, title: string, change: Row = {}): Row => ({ id, project_id: projectId, project_name: "示範專案", project_archived: false, title, text: "", work_kind: "SIMPLE", kind_label: label("簡單檢查"), input_lines: ["文件：堆肥筆記.md"],
  trigger: "TIME", rule: { repeat: "WEEKLY", at: "08:00", zone: "Asia/Taipei", weekdays: [0], on: null }, document_id: null, document_title: null, document_seen: null, late: "RUN_ONCE", wait_hours: 24, ends_on: "2027-03-01", max_requests: 5, asked: 2,
  next_run_at: "2027-01-11T00:00:00Z", upcoming: ["2027-01-11T00:00:00Z", "2027-01-18T00:00:00Z"], status: "ACTIVE", status_code: null, revision: 3, created_at: "2027-01-01T00:00:00Z",
  history: [run("ASKED"), run("EXPIRED"), run("STARTED", { loop_id: "l1", loop_status: "COMPLETED" }), run("SKIPPED_WAITING", { request_id: null })], ...change });

class Backend {
  sent: Sent[] = [];
  schedules: Row[] = [schedule("s1", "每週檢查"), schedule("s2", "新版本時檢查", { trigger: "DOCUMENT", rule: null, document_id: "d1", document_title: "堆肥筆記.md", document_seen: 1, next_run_at: null, upcoming: [], history: [] })];
  campaign: Row = { goal_id: goalId, project_id: projectId, question: "堆肥能保水嗎？", criteria: ["只算有量測的句子"], status: "DRAFT", closed: false, confirmed: false, content_hash: "a".repeat(64), last_day: "2027-02-01", used: 1, budget: 10, enough: 2,
    hypotheses: 1, documents: 1, evidence: 0, revision: 1, dossier: { hypotheses: [{ key: "H1", statement: "堆肥較濕" }], documents, enough_quotes: "2", budget_steps: "10", language: "zh" }, judged: { H1: 0 },
    steps: [{ request_id: "r1", kind: "RESEARCH_FIND_PASSAGES", asked_at: "2027-01-02T00:00:00Z", state: "STARTED", loop_id: "l1", loop_status: "COMPLETED" }],
    refusals: { RESEARCH_FIND_PASSAGES: null, RESEARCH_EVIDENCE_TABLE: "RESEARCH_NO_EVIDENCE_YET", RESEARCH_COMPARISON: "RESEARCH_NO_EVIDENCE_YET", SUMMARIZE: null, RESEARCH_REPORT: "RESEARCH_NO_EVIDENCE_YET" } };

  read(path: string): unknown {
    const root = `/control/projects/${projectId}`;
    const passages = { passages: [{ hypothesis: "H1", quote: "加了堆肥的土較濕。", terms: ["堆肥"], anchor: { document_id: "d1", version: 1, title: "堆肥筆記.md", place: "第 3 行", passage: 1 } }] };
    const reads: Record<string, unknown> = { "/control/projects": { projects: [{ id: projectId, name: "示範專案", status: "ACTIVE" }] }, "/control/schedules": { schedules: this.schedules, runner: { state: "WORKING", error: null } },
      [`${root}/schedules`]: { schedules: this.schedules, runner: { state: "WORKING", error: null } }, "/control/work-kinds": { kinds }, [`${root}/research`]: { campaigns: [this.campaign] }, [`${root}/research/${goalId}`]: { campaign: this.campaign },
      [`${root}/knowledge/documents`]: { documents: [], state: "READY" }, "/control/loops/l1/iterations": { iterations: [{ job_id: "j1" }] },
      "/control/jobs/j1/outputs": { outputs: [{ name: "passages.json", kind: "json", size: 10, sha256: "b".repeat(64), media_type: "application/json" }] }, "/control/jobs/j1/outputs/passages.json": passages };
    return reads[path] ?? {};
  }

  async answer(route: Route): Promise<void> {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (request.method() === "GET") return route.fulfill({ json: this.read(path) });
    const body = (request.postDataJSON() ?? {}) as Row;
    this.sent.push({ path, body });
    if (path.endsWith("/s1/pause")) this.schedules = [{ ...this.schedules[0], status: "PAUSED", next_run_at: null, upcoming: [] }, ...this.schedules.slice(1)];
    if (path.endsWith("/s2/delete")) return route.fulfill({ status: 409, json: { detail: "SCHEDULE_CHANGED_SINCE_READ" } });
    if (path.endsWith("/confirm")) this.campaign = { ...this.campaign, confirmed: true, status: "ACTIVE" };
    if (path.endsWith("/edit")) { const { expected_revision: _seen, ...dossier } = body; this.campaign = { ...this.campaign, dossier, revision: 2, evidence: 1, refusals: { ...(this.campaign.refusals as Row), RESEARCH_EVIDENCE_TABLE: null } }; }
    return route.fulfill({ json: { campaign: this.campaign, schedule: this.schedules[0], run: { id: "r2" } } });
  }
}

async function open(page: Page, name: string): Promise<Backend> {
  const backend = new Backend();
  page.on("dialog", (dialog) => void dialog.accept());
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

const AXE = readFileSync(createRequire(import.meta.url).resolve("axe-core/axe.min.js"), "utf8");
/** accessibility.spec.ts sees every page without data; these two are mostly forms and lists, so they are checked filled. */
async function violations(page: Page): Promise<string[]> {
  await page.evaluate(AXE);
  return page.evaluate(async () => (await (window as unknown as { axe: { run: (root: Document, options: object) => Promise<{ violations: { id: string; nodes: { target: string[] }[] }[] }> } }).axe
    .run(document, { runOnly: { type: "tag", values: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"] } })).violations.flatMap((found) => found.nodes.map((node) => `${found.id} ${node.target.join(" ")}`)));
}

const fits = (page: Page): Promise<boolean> => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);

for (const width of [1366, 390]) {
  test.describe(`${width} px`, () => {
    test.use({ viewport: { width, height: 844 } });

    test("schedules show the next times, what waits and why; pause and create send only what was chosen", async ({ page }) => {
      const backend = await open(page, "排程");
      const card = page.getByTestId("schedule").first();
      await expect(card).toContainText("每週星期一 08:00（Asia/Taipei）");
      await expect(card.getByTestId("schedule-next").getByRole("listitem")).toHaveCount(2);
      await expect(card.locator('[data-state="ASKED"]')).toContainText("等待您核准");
      await expect(card.locator('[data-state="ASKED"]')).toContainText("若沒有人回覆");
      await expect(card.locator('[data-state="STARTED"]').getByRole("button", { name: "開啟執行" })).toBeVisible();
      await expect(page.getByTestId("schedule").nth(1)).toContainText("第 2 版");
      await expect(page.getByTestId("schedule-how")).toContainText("您核准之前不會執行");
      expect(await fits(page)).toBe(true);
      expect(await violations(page)).toEqual([]);
      await card.getByRole("button", { name: "暫停", exact: true }).click();
      await expect(card.getByRole("button", { name: "繼續", exact: true })).toBeVisible();
      expect(backend.sent[0]).toEqual({ path: "/control/schedules/s1/pause", body: { expected_revision: 3 } });
      await page.getByTestId("schedule").nth(1).getByRole("button", { name: "刪除", exact: true }).click();
      await expect(page.getByTestId("schedule-new")).toContainText("您開啟後排程已有變更");

      const form = page.getByTestId("schedule-form");
      const create = form.getByRole("button", { name: "建立排程" });
      await form.locator("input[name=schedule-title]").fill("平日檢查");
      await form.locator("select[name=schedule-repeat]").selectOption("WEEKLY");
      await expect(create).toBeDisabled();
      await form.locator("input[name=schedule-day-4]").check();
      await form.locator("input[name=schedule-zone]").fill("Europe/Berlin");
      await form.locator("select[name=schedule-late]").selectOption("SKIP");
      await create.click();
      await expect(form.locator("input[name=schedule-title]")).toHaveValue("");
      expect(backend.sent.at(-1)?.body).toMatchObject({ title: "平日檢查", work_kind: "SIMPLE", repeat: "WEEKLY", weekdays: [4], time_zone: "Europe/Berlin", late: "SKIP", document_id: null, wait_hours: 24 });
    });

    test("a campaign is confirmed, takes a found passage without judging it, and asks only for saved work", async ({ page }) => {
      const backend = await open(page, "研究");
      await expect(page.getByTestId("research-limits")).toContainText("不會證明任何假設");
      await page.getByTestId("research-campaign").getByRole("button").click();
      await page.getByRole("button", { name: "確認問題" }).click();
      await expect(page.getByRole("button", { name: "確認問題" })).toBeHidden();
      const steps = page.getByTestId("research-steps");
      await expect(steps.locator("[data-step=RESEARCH_REPORT]")).toBeDisabled();
      await expect(steps).toContainText("請先填寫至少一段引文");
      await page.getByRole("button", { name: "顯示段落" }).click();
      await page.getByRole("button", { name: "加入為引文" }).click();
      await expect(page.getByRole("button", { name: "已加入" })).toBeDisabled();
      await expect(steps.locator("[data-step=RESEARCH_FIND_PASSAGES]")).toBeDisabled();
      expect(await fits(page)).toBe(true);
      expect(await violations(page)).toEqual([]);
      await page.getByRole("button", { name: "儲存研究資料" }).click();
      await expect(page.getByTestId("research-dossier")).toContainText("研究資料已儲存");
      const edit = backend.sent.find((item) => item.path.endsWith("/edit"));
      expect(edit?.body).toMatchObject({ expected_revision: 1, evidence: [{ hypothesis: "H1", document: "D1", quote: "加了堆肥的土較濕。", stance: "OPEN" }] });
      await steps.locator("[data-step=RESEARCH_EVIDENCE_TABLE]").click();
      await expect.poll(() => backend.sent.at(-1)?.path).toContain(`/research/${goalId}/steps`);
      expect(backend.sent.at(-1)?.body).toMatchObject({ kind: "RESEARCH_EVIDENCE_TABLE", expected_revision: 2 });
    });
  });
}
