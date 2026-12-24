// SPDX-License-Identifier: AGPL-3.0-only
// A task sent from the phone, in the Control Center: found in the decisions, given its kind of work and inputs, and then a
// normal request with its own approval. Synthetic answers only.
import { expect, test, type Page, type Request } from "@playwright/test";
import { answerWork, requestId, requestRun } from "./work-fixtures";

const projectId = "11111111-1111-4111-8111-111111111111";
const draftId = "88888888-0000-4000-8000-000000000008";
type Row = Record<string, unknown>;
const remote = { written_by: "owner-phone", priority: "HIGH", deadline: "2026-12-30T09:00:00Z", attachments: 0, continued_by: null as string | null, dismissed: false };

async function open(page: Page, writes: Request[], change: Row = {}): Promise<void> {
  let draft: Row = requestRun({ id: draftId, project_id: projectId, title: "Check the manual", text: "Check the links in the manual", state: "DRAFT", step: null, approval: null, remote, draft_id: null, ...change });
  await page.route("**/api/**", (route) => route.fulfill({ json: {} }));
  await page.route("**/api/projects", (route) => route.fulfill({ json: { projects: [] } }));
  await page.route("**/api/mission-control", (route) => route.fulfill({ json: { projects: [], system_health: { checks: [], state: "ready" } } }));
  await page.route(/\/control\//, (route) => route.fulfill({ json: {} }));
  await page.route("**/control/decisions*", (route) => route.fulfill({ json: { truncated: false, items: draft.state === "DRAFT" ? [{ id: `draft:${draftId}`, kind: "DRAFT", where: "REQUEST_PAGE", project_id: projectId,
    project_name: "Synthetic", goal_id: null, approval_id: null, request_id: draftId, created_at: "2026-12-24T01:00:00Z", title: "Check the manual", evidence: { request_text: "Check the links in the manual", written_by: "owner-phone", priority: "HIGH", deadline: null } }] : [] } }));
  await answerWork(page, projectId, writes, (route) => { draft = { ...draft, remote: { ...remote, continued_by: requestId } }; return route.fulfill({ json: { run: requestRun({ project_id: projectId, draft_id: draftId }) } }); });
  await page.route(`**/control/work-requests/${requestId}/run`, (route) => route.fulfill({ json: { run: requestRun({ project_id: projectId, draft_id: draftId }) } }));
  await page.route(`**/control/work-requests/${draftId}/**`, (route) => {
    if (route.request().method() === "POST") { writes.push(route.request()); draft = { ...draft, state: "DISMISSED", remote: { ...remote, dismissed: true } }; }
    return route.fulfill({ json: { run: draft } });
  });
  await page.goto("/operator.html");
  await page.getByRole("button", { name: "Control Center" }).click();
  await page.locator("input[name=control-token]").fill("synthetic-control-value");
  await page.getByRole("button", { name: "使用 token" }).click();
  await page.goto("/operator.html#/decisions");
  await expect(page.getByTestId("decision").getByTestId("phone-quote")).toContainText("由 owner-phone 在手機上撰寫，PADOS 未經查核。");
  await page.getByTestId("decision").filter({ hasText: "手機送來的任務" }).getByRole("button", { name: "選擇工作類型" }).click();
}

test("a task from the phone gets its kind of work and becomes a request with its own approval", async ({ page }) => {
  const writes: Request[] = [];
  await page.setViewportSize({ width: 390, height: 844 });
  await open(page, writes);
  await expect(page.getByTestId("remote-draft")).toContainText("這是草稿");
  await expect(page.getByTestId("remote-draft")).toContainText("高");
  await expect(page.getByTestId("phone-quote").locator("blockquote")).toHaveText("Check the links in the manual");
  await expect(page.getByTestId("phone-quote")).toContainText("由 owner-phone 在手機上撰寫");
  await expect(page.getByRole("button", { name: "核准", exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: "選擇工作類型" }).click();
  const form = page.getByRole("form");
  await expect(form.locator("textarea[name=text]")).toHaveValue("Check the links in the manual");
  await expect(form.locator("select[name=project]")).toBeDisabled();
  await expect(form.locator("select[name=work-kind]")).toHaveValue("");
  await expect(form.locator("button[type=submit]")).toBeDisabled();
  await form.locator("select[name=work-kind]").selectOption("CHECK_LINKS");
  await expect(form.locator("textarea[name=text]")).toHaveValue("Check the links in the manual");
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBe(0);
  await form.locator("button[type=submit]").click();
  await expect(page.getByRole("button", { name: "核准", exact: true })).toBeVisible();
  const body = writes[0].postDataJSON() as Row;
  expect([body.draft_id, body.work_kind, body.text]).toEqual([draftId, "CHECK_LINKS", "Check the links in the manual"]);
  await page.getByRole("button", { name: "開啟原本送來的任務" }).click();
  await expect(page.getByTestId("remote-draft")).toContainText("已補齊");
  await expect(page.getByRole("button", { name: "擱置" })).toHaveCount(0);
});

test("words that do not fit are not cut, and a task can be put aside", async ({ page }) => {
  const writes: Request[] = [];
  await open(page, writes, { text: "x".repeat(1610) });
  await page.getByRole("button", { name: "選擇工作類型" }).click();
  await page.locator("select[name=work-kind]").selectOption("CHECK_LINKS");
  await expect(page.getByTestId("work-compose")).toContainText("多了 10 字");
  await expect(page.locator("form button[type=submit]").last()).toBeDisabled();
  await page.goBack();
  await page.goto("/operator.html#/decisions");
  await page.getByTestId("decision").getByRole("button", { name: "選擇工作類型" }).click();
  page.once("dialog", (dialog) => void dialog.accept());
  await page.getByRole("button", { name: "擱置" }).click();
  await expect(page.getByTestId("remote-draft")).toContainText("這個任務已擱置");
  await expect(page.getByRole("button", { name: "選擇工作類型" })).toHaveCount(0);
  expect(new URL(writes[0].url()).pathname).toBe(`/control/work-requests/${draftId}/dismiss`);
});
