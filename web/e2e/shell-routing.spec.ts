import { expect, test, type Page } from "@playwright/test";
import { openPage } from "./navigation";

// Mocked API: the Control Center opens on a page a person works in; every page has an address that survives reload, back
// and forward; text that was not sent is not lost without a question; and the keyboard arrives where the page is.
const projectId = "11111111-1111-4111-8111-111111111111";
const goalId = "33333333-3333-4333-8333-333333333333";
const project = { id: projectId, name: "Synthetic", status: "active" };
const goal = { id: goalId, root_id: goalId, project_id: projectId, version: 1, status: "ACTIVE", closed: false, objective: "Ship the guide",
  desired_outcomes: [], success_criteria: ["done"], constraints: [], content_hash: "a".repeat(64), risk_level: "LOW", confirmed: true, created_at: "2026-12-24T00:00:00Z" };

async function open(page: Page, hash = ""): Promise<string[]> {
  const writes: string[] = [];
  page.on("request", (request) => { if (request.method() !== "GET") writes.push(request.url()); });
  await page.route("**/api/**", (route) => route.fulfill({ json: { projects: [], runs: [], events: [], memories: [], pagination: { total: 0 } } }));
  await page.route("**/api/projects?*", (route) => route.fulfill({ json: { projects: [project], pagination: { total: 1 } } }));
  await page.route("**/control/**", (route) => route.fulfill({ status: 404, json: {} }));
  await page.route("**/control/projects?*", (route) => route.fulfill({ json: { projects: [project] } }));
  await page.route("**/control/projects", (route) => route.fulfill({ json: { projects: [project] } }));
  await page.route(`**/control/projects/${projectId}/goals`, (route) => route.fulfill({ json: { status: "ok", goals: [goal] } }));
  await page.route("**/identity/v1/session", (route) => route.fulfill({ json: { enabled: true, authenticated: true, device_id: "dev_1", device_label: "Test", auth_method: "PAIRING",
    csrf_token: "synthetic-csrf", created_at: "2026-12-24T00:00:00Z", idle_expires_at: "2026-12-25T00:00:00Z", absolute_expires_at: "2026-12-30T00:00:00Z", providers: [] } }));
  await page.goto(`/operator.html${hash}`);
  return writes;
}

const heading = (page: Page, name: string) => page.getByRole("heading", { level: 1, name, exact: true });
const address = (page: Page) => page.evaluate(() => window.location.hash);

test("opens on goals and tasks, not on the document workspace, which stays reachable", async ({ page }) => {
  await open(page);
  await expect(heading(page, "目標與任務")).toBeVisible();
  await expect(page).toHaveTitle("目標與任務 · PADOS");
  expect(await address(page)).toBe("#/goals");
  await openPage(page, "corpus");
  await expect(heading(page, "Corpus 文件工作區")).toBeVisible();
  expect(await address(page)).toBe("#/corpus");
});

test("reload, back and forward keep the page; an address that names nothing opens the first page", async ({ page }) => {
  await open(page, "#/memory");
  await expect(heading(page, "記憶瀏覽器")).toBeVisible();
  await openPage(page, "settings");
  await expect(heading(page, "設定")).toBeVisible();
  await page.reload();
  await expect(heading(page, "設定")).toBeVisible();
  await page.goBack();
  await expect(heading(page, "記憶瀏覽器")).toBeVisible();
  await expect(page).toHaveTitle("記憶 · PADOS");
  await page.goForward();
  await expect(heading(page, "設定")).toBeVisible();
  await page.goto("/operator.html#/no-such-page");
  await expect(heading(page, "目標與任務")).toBeVisible();
  expect(await address(page)).toBe("#/goals");
});

test("a link opens a goal; opening one from the list writes its address", async ({ page }) => {
  await open(page);
  await page.getByRole("button", { name: "Ship the guide" }).click();
  expect(await address(page)).toBe(`#/goals?project=${projectId}&goal=${goalId}`);
  await page.goBack();
  await expect(page.getByTestId("goal-list")).toBeVisible();
});

test("text that was not sent is kept unless the person agrees to lose it", async ({ page }) => {
  const writes = await open(page);
  const objective = page.getByTestId("new-goal").locator("textarea, input").first();
  await objective.fill("Words that nobody has saved");
  const questions: string[] = [];
  page.once("dialog", (dialog) => { questions.push(dialog.message()); void dialog.dismiss(); });
  await openPage(page, "monitor");
  await expect(objective).toHaveValue("Words that nobody has saved");
  expect(await address(page)).toBe("#/goals");
  expect(questions).toEqual(["這個頁面有尚未送出的文字。要離開並放棄這些文字嗎？"]);
  page.once("dialog", (dialog) => void dialog.accept());
  await openPage(page, "monitor");
  expect(await address(page)).toBe("#/monitor");
  // Nothing was typed here: the next change of page does not ask, and nothing was sent at any time.
  let asked = false;
  page.on("dialog", (dialog) => { asked = true; void dialog.dismiss(); });
  await openPage(page, "memory");
  await expect(heading(page, "記憶瀏覽器")).toBeVisible();
  expect(asked).toBe(false);
  expect(writes).toEqual([]);
});

test("the back button also asks, and stays on the page when the person says no", async ({ page }) => {
  await open(page, "#/memory");
  await openPage(page, "goals");
  const objective = page.getByTestId("new-goal").locator("textarea, input").first();
  await objective.fill("Still here");
  page.once("dialog", (dialog) => void dialog.dismiss());
  await page.goBack().catch(() => null);
  await expect(objective).toHaveValue("Still here");
  await expect.poll(() => address(page)).toBe("#/goals");
  page.once("dialog", (dialog) => void dialog.accept());
  await page.goBack().catch(() => null);
  await expect(heading(page, "記憶瀏覽器")).toBeVisible();
});

test("a search box keeps the focus and every letter while its answers arrive", async ({ page }) => {
  await open(page, "#/memory");
  const asked: string[] = [];
  await page.route("**/api/memories?*", async (route) => {
    asked.push(new URL(route.request().url()).searchParams.get("q") ?? "");
    await new Promise((resolve) => setTimeout(resolve, 150));
    await route.fulfill({ json: { memories: [{ memory_id: "m1", title: `Found ${asked[asked.length - 1]}`, content_summary: "", verification_status: "VERIFIED", freshness_status: "CURRENT", importance: 1, source_type: "note" }], pagination: { total: 1 } } });
  });
  const box = page.getByRole("searchbox", { name: "搜尋記憶" });
  await box.click();
  await page.keyboard.type("pump", { delay: 40 });
  await expect(page.getByText("Found pump")).toBeVisible();
  await page.keyboard.type(" oil", { delay: 40 });
  await expect(page.getByText("Found pump oil")).toBeVisible();
  await expect(box).toBeFocused();
  await expect(box).toHaveValue("pump oil");
  expect(asked.filter(Boolean)).toEqual(["pump", "pump oil"]);  // one request for a word, not one for every letter
});

test("the keyboard: skip link first, focus moves to the new page, and the phone menu closes with Escape", async ({ page }) => {
  await open(page);
  await expect(heading(page, "目標與任務")).toBeVisible();
  await page.keyboard.press("Tab");
  await expect(page.getByRole("link", { name: "跳到頁面內容" })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.locator("#main")).toBeFocused();
  expect(await address(page)).toBe("#/goals");
  await openPage(page, "settings");
  await expect(page.locator("#main")).toBeFocused();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.locator(".nav-menu").click();
  await page.locator('#control-nav [data-page="goals"]').focus();
  await page.keyboard.press("Escape");
  await expect(page.locator(".nav-menu")).toBeFocused();
  await expect(page.locator("#control-nav")).toBeHidden();
});

test("a page that cannot read its answer says so, and the other pages go on working", async ({ page }) => {
  await open(page);
  await page.route("**/api/health", (route) => route.fulfill({ json: { unexpected: true } }));
  await openPage(page, "dashboard");
  await expect(page.getByTestId("page-failed")).toBeVisible();
  await openPage(page, "settings");
  await expect(heading(page, "設定")).toBeVisible();
});

test("the work map keeps its view when another page was open in between", async ({ page }) => {
  await open(page);
  await openPage(page, "workmap");
  const views = page.getByRole("main").locator(".map-modes button");
  const other = views.nth(await views.first().getAttribute("aria-pressed") === "true" ? 1 : 0);  // not the one it opens with
  await expect(other).toHaveAttribute("aria-pressed", "false");
  await other.click();
  await openPage(page, "settings");
  await openPage(page, "workmap");
  await expect(other).toHaveAttribute("aria-pressed", "true");
});
