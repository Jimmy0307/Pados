// SPDX-License-Identifier: AGPL-3.0-only
// The runs, projects and tasks of the Remote console on a 390 px phone: only offered actions have a button, an action whose
// answer is lost never looks done, and the keyboard reaches everything. Synthetic answers; no Home Base is contacted.
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { expect, test, type Page, type Route } from "@playwright/test";

test.use({ viewport: { width: 390, height: 844 } });
const AXE = readFileSync(createRequire(import.meta.url).resolve("axe-core/axe.min.js"), "utf8");
type Row = Record<string, unknown>;

const run = (id: string, change: Row = {}): Row => ({ run_id: id, project_id: "p-1", goal: "Index the library", bucket: "RUNNING", status: "RUNNING",
  progress_status: "WORKING", started_at: "2026-12-24T01:00:00Z", controls: ["pause", "cancel"], ...change });

class HomeBase {
  up = true;
  loseAnswer = false;
  outcome: string | null = null;
  runs = [run("loop:1"), run("loop:2", { goal: "", project_id: "p-2", bucket: "STOPPED", status: "WAITING_HUMAN", controls: ["cancel"] }),
    run("loop:3", { goal: "Finished work", bucket: "COMPLETED", status: "COMPLETED", controls: [] })];
  tasks: Row[] = [];
  posts: { path: string; body: Row }[] = [];

  attention(): Row {
    const names: [string, string][] = [["running", "RUNNING"], ["stopped", "STOPPED"], ["waiting_approval", "WAITING_APPROVAL"], ["failed", "FAILED"], ["completed", "COMPLETED"], ["cancelled", "CANCELLED"]];
    return { needs_attention: [], projection: "PADOS_READ_MODEL_NOT_AUTHORITY", project_names: { "p-1": "Library", "p-2": "Garden" },
      ...Object.fromEntries(names.map(([key, bucket]) => [key, this.runs.filter((item) => item.bucket === bucket)])) };
  }

  apply(path: string, body: Row): Row {
    const [, id, action] = /jobs\/([^/]+)\/(pause|cancel)$/.exec(path) ?? [];
    if (!id) {
      const known = this.tasks.some((task) => task.intent === body.intent_id);
      if (!known) this.tasks = [...this.tasks, { intent: body.intent_id, request_id: `r-${this.tasks.length}`, task_id: `t-${this.tasks.length}`, project_id: body.project_id,
        original_intent: body.human_message, classification: "INTERNAL", priority: "NORMAL", deadline: null, created_at: "2026-12-24T02:00:00Z", stage: "DRAFT",
        work_kind: null, run_id: null, assignments: [], artifacts: [], receipts: [] }];
      return { intent_id: body.intent_id, outcome: "SUBMITTED" };
    }
    if (this.outcome) return { intent_id: body.intent_id, outcome: this.outcome };
    this.runs = this.runs.map((item) => item.run_id !== decodeURIComponent(id) ? item : action === "pause"
      ? { ...item, bucket: "STOPPED", status: "PAUSED", controls: ["cancel"] } : { ...item, bucket: "CANCELLED", status: "CANCELLED", controls: [] });
    return { intent_id: body.intent_id, outcome: action === "pause" ? "PAUSED" : "CANCEL_COMPLETED" };
  }

  async answer(route: Route): Promise<void> {
    if (!this.up) return route.abort("internetdisconnected");
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (request.method() === "POST") {
      const body = request.postDataJSON() as Row;
      this.posts.push({ path, body });
      const answer = this.apply(path, body);
      if (!this.loseAnswer) return route.fulfill({ json: answer });
      this.up = false;  // applied at the Home Base, and the connection breaks before the answer arrives
      return route.abort("connectionreset");
    }
    const reads: Record<string, unknown> = { "/remote/v1/attention": this.attention(), "/remote/v1/nodes": { status: "COMPUTE_NODES_NOT_CONFIGURED", nodes: [], model_endpoints_exposed: false },
      "/remote/v1/work-map": { projects: ["p-1", "p-2"], project_names: { "p-1": "Library", "p-2": "Garden" }, tasks: this.tasks, runs: this.runs, projection: "x", semantic_authority: "x" } };
    return path in reads ? route.fulfill({ json: reads[path] }) : route.fulfill({ status: 404, json: { detail: "not mocked" } });
  }
}

async function signIn(page: Page, home: HomeBase, locale: "en" | "zh-TW" = "en"): Promise<void> {
  await page.route("**/remote/v1/**", (route) => home.answer(route));
  await page.goto("/");
  await page.getByRole("button", { name: "English", exact: true }).click();
  await page.getByLabel("Actor").fill("owner");
  await page.getByLabel("Access proof").fill("synthetic-proof");
  await page.getByLabel("Confirm Home Base origin").check();
  await page.getByRole("button", { name: "Connect" }).click();
  await expect(page.getByText("HOME BASE ONLINE / REMOTE CONNECTED")).toBeVisible();
  if (locale !== "en") await page.getByRole("button", { name: "中文", exact: true }).click();
}

const tab = (page: Page, name: string) => page.getByRole("navigation", { name: "PADOS views" }).getByRole("button", { name, exact: true });
const row = (page: Page, id: string) => page.locator(`[data-run="${id}"]`);

test("a run is paused and cancelled, and only offered actions have a button", async ({ page }) => {
  const home = new HomeBase();
  page.on("dialog", (dialog) => void dialog.accept());
  await signIn(page, home);
  await tab(page, "Jobs").click();
  await expect(row(page, "loop:3").getByRole("button")).toHaveCount(0);
  await expect(row(page, "loop:2").getByRole("button")).toHaveCount(1);
  await expect(row(page, "loop:2")).toContainText("Title kept at the home computer");
  await expect(row(page, "loop:2")).toContainText("Garden");
  await row(page, "loop:1").getByRole("button", { name: "Pause: Index the library" }).click();
  await expect(page.getByRole("status")).toHaveText("pause: the run is paused. It goes on only at the home computer.");
  await expect(row(page, "loop:1").getByRole("button")).toHaveCount(1);
  await row(page, "loop:1").getByRole("button", { name: "Cancel: Index the library" }).click();
  await expect(page.getByRole("status")).toHaveText("cancel: the run is cancelled.");
  await expect(row(page, "loop:1").getByRole("button")).toHaveCount(0);
  expect(home.posts.map((post) => post.path)).toEqual(["/remote/v1/jobs/loop%3A1/pause", "/remote/v1/jobs/loop%3A1/cancel"]);
  expect(Object.keys(home.posts[0].body).sort()).toEqual(["intent_id", "project_id"]);
  expect(home.posts[0].body.intent_id).not.toBe(home.posts[1].body.intent_id);
});

test("a refusal of the Home Base and a declined question are not shown as done", async ({ page }) => {
  const home = new HomeBase();
  home.outcome = "JOB_BUSY";
  await signIn(page, home);
  await tab(page, "Jobs").click();
  page.once("dialog", (dialog) => void dialog.dismiss());
  await row(page, "loop:1").getByRole("button", { name: /Cancel/ }).click();
  expect(home.posts).toEqual([]);
  await row(page, "loop:1").getByRole("button", { name: /Pause/ }).click();
  await expect(page.getByRole("status")).toContainText("not done. A step holds the run");
  await expect(page.locator(".rc-notice-open")).toBeVisible();
  await expect(row(page, "loop:1")).toContainText("Running");
});

test("a lost answer is said to be lost, and after the reconnect the state is the one of the Home Base", async ({ page }) => {
  const home = new HomeBase();
  await signIn(page, home);
  await tab(page, "Jobs").click();
  home.loseAnswer = true;
  await row(page, "loop:1").getByRole("button", { name: /Pause/ }).click();
  await expect(page.getByRole("status")).toContainText("may or may not have been applied");
  await expect(page.getByRole("region", { name: "Connectivity" })).toContainText("RECONNECTING");
  await expect(row(page, "loop:1").getByRole("button", { name: /Pause/ })).toBeDisabled();
  home.loseAnswer = false;
  home.up = true;
  await expect(page.getByRole("status")).toHaveText("The answer to “pause” for “Index the library” was lost. The Home Base now reports: Paused.", { timeout: 12_000 });
  await expect(row(page, "loop:1")).toContainText("Paused");
  expect(home.posts).toHaveLength(1);  // never sent again by itself
});

test("a task whose answer was lost is found again, and sending it again makes no second task", async ({ page }) => {
  const home = new HomeBase();
  await signIn(page, home);
  await tab(page, "Tasks").click();
  await page.getByLabel("Project").selectOption({ label: "Library" });
  await page.getByLabel("What should be done?").fill("Count the books");
  home.loseAnswer = true;
  await page.getByRole("button", { name: "Create task" }).click();
  await expect(page.getByRole("status")).toContainText("may or may not have been applied");
  await expect(page.getByLabel("What should be done?")).toHaveValue("Count the books");
  home.loseAnswer = false;
  home.up = true;
  await expect(page.getByRole("status")).toContainText("the task did arrive", { timeout: 12_000 });
  await page.getByRole("button", { name: "Create task" }).click();
  await expect(page.getByRole("status")).toContainText("It waits as a draft at the home computer");
  expect(home.posts[1].body.intent_id).toBe(home.posts[0].body.intent_id);
  expect(home.tasks).toHaveLength(1);
});

test("projects lead to their runs, and the keyboard opens and closes the details", async ({ page }) => {
  const home = new HomeBase();
  await signIn(page, home);
  await tab(page, "Projects").focus();
  await page.keyboard.press("Enter");
  const open = page.getByRole("button", { name: "Show runs: Garden" });
  await open.focus();
  await page.keyboard.press("Enter");
  await expect(page.locator("[data-run]")).toHaveCount(1);
  await tab(page, "Map").click();
  const card = page.getByRole("button", { name: /Index the library/ });
  await card.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("complementary")).toContainText("Library");
  await expect(page.getByRole("complementary").getByRole("button")).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("complementary")).toHaveCount(0);
  await expect(card).toBeFocused();
});

for (const theme of ["dark", "light"] as const) {
  test(`every view fits 390 px, follows the accessibility rules and shows no raw code, in both languages (${theme})`, async ({ page }) => {
    await page.addInitScript((value) => window.localStorage.setItem("pados.preferences.v1", JSON.stringify({ theme: value })), theme);
    for (const locale of ["en", "zh-TW"] as const) {
      const home = new HomeBase();
      home.apply("/remote/v1/intents", { intent_id: "i", project_id: "p-1", human_message: "Count the books" });
      home.runs.push(run("cand-1", { goal: "Accept me", bucket: "WAITING_APPROVAL", status: "HUMAN_REVIEW_REQUIRED", semantic_commit_status: "ACCEPTED_PENDING_HUMAN_DECISION", approval_ref: "a-1", controls: [] }));
      await signIn(page, home, locale);
      const tabs = page.locator(".rc-tabs button");
      for (let index = 0; index < 6; index += 1) {
        await tabs.nth(index).click();
        await page.evaluate(AXE);
        const found = await page.evaluate(async () => {
          const { violations } = await window.axe.run(document, { runOnly: { type: "tag", values: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"] } });
          const raw = [...document.querySelectorAll("main *")].filter((node) => !node.closest("code, input, select") && [...node.childNodes].some((child) => child.nodeType === 3 && /\b[A-Z]{2,}(_[A-Z0-9]+)+\b/.test(child.textContent ?? ""))).map((node) => node.textContent);
          return { violations: violations.map((item) => `${item.id} ${item.nodes[0].target.join(" ")} ${item.nodes[0].failureSummary}`), raw, over: document.documentElement.scrollWidth - document.documentElement.clientWidth };
        });
        expect(found, `${locale} view ${index}`).toEqual({ violations: [], raw: [], over: 0 });
      }
    }
  });
}
