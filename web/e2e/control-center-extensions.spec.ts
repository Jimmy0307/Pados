import { test, expect, type Page, type Request } from "@playwright/test";

// Mocked API: the 擴充功能 (Extensions) page. It reads one route and writes nothing, says what is only found, changed or
// never tested, shows a stranger's tool name as text, links to the approval, and fits a phone in both languages.
const paired = { enabled: true, authenticated: true, device_id: "dev_0123456789abcdef", device_label: "Test browser", auth_method: "device_pairing",
  expires_at: "2026-12-24T10:00:00Z", idle_expires_at: "2026-12-23T12:00:00Z", csrf_token: "synthetic-csrf-value", providers: [] };
const project = "11111111-1111-4111-8111-111111111111";
const part = <Item,>(...items: Item[]) => ({ code: null as string | null, items });
const extensions = {
  clients: part({ name: "claude-code", state: "ACTIVE", scopes: ["projects:read", "drafts:write"], project_ids: [project], max_classification: "PUBLIC", expires_at: "2027-03-01T00:00:00Z" }),
  servers: part({ server_id: "local-tools", transport: "stdio", where: "python.exe", state: "ENABLED", project_ids: [project], max_classification: "PUBLIC", discovered_at: "2026-12-24T00:00:00Z",
    tools: [{ name: "add", state: "AUTHORISED", validated: true }, { name: "read_file", state: "CHANGED", validated: false }, { name: `<img src=x onerror=alert(1)>${"x".repeat(100)}`, state: "DISCOVERED", validated: false }] }),
  steps: part({ step_id: `mcpstep-${"0".repeat(32)}`, server_id: "local-tools", tool: "add", project_id: project, status: "PROPOSED", code: null, approval_id: "99999999-9999-4999-8999-999999999999" }),
  skills: { code: "SKILLS_INVALID", items: [] },
  runtimes: part({ name: "rea", state: "NOT_CONFIGURED", evidence: "NOT_LIVE_VALIDATED", project_ids: [], max_classification: null, expected_version: null }),
};

async function openExtensions(page: Page): Promise<Request[]> {
  const requests: Request[] = [];
  await page.route("**/api/**", (route) => route.fulfill({ json: {} }));
  await page.route("**/api/projects", (route) => route.fulfill({ json: { projects: [] } }));
  await page.route("**/api/projects?*", (route) => route.fulfill({ json: { projects: [], pagination: { total: 0 } } }));
  await page.route("**/api/decision-inbox", (route) => route.fulfill({ json: { count: 0, items: [] } }));
  await page.route("**/api/mission-control", (route) => route.fulfill({ json: { projects: [], projection_only: true, authority: "X",
    system_health: { alive: true, configured: true, usable: true, ready: true, degraded: false, blocked: false, state: "ready", checks: [] } } }));
  await page.route("**/identity/v1/session", (route) => route.fulfill({ json: paired }));
  await page.route("**/control/**", (route) => { requests.push(route.request()); return route.fulfill({ json: {} }); });
  await page.route("**/control/providers", (route) => route.fulfill({ status: 503, json: { detail: "SYNTHETIC" } }));
  await page.route("**/control/extensions", (route) => {
    requests.push(route.request());
    return route.fulfill({ json: { status: "ok", ...extensions } });
  });
  await page.goto("/operator.html");
  await page.getByRole("button", { name: "Control Center" }).click();
  await openPage(page, "擴充功能");
  await expect(page.getByRole("heading", { level: 1, name: "擴充功能" })).toBeVisible();
  return requests;
}

async function openPage(page: Page, name: string): Promise<void> {
  const menu = page.locator(".nav-menu"); // on a narrow screen the pages are behind it
  if (await menu.isVisible()) await menu.click();
  await page.getByRole("navigation", { name: "控制中心導覽" }).getByRole("button", { name, exact: true }).click();
}

const overflow = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

test("shows the real states, a stranger's words as text, and writes nothing", async ({ page }) => {
  const requests = await openExtensions(page);
  const servers = page.getByTestId("extensions-servers");
  await expect(servers.getByText("AUTHORISED", { exact: true })).toBeVisible();
  await expect(servers).toContainText("重新核准之前不能使用");
  await expect(servers).toContainText("<img src=x onerror=alert(1)>");
  await expect(servers.locator("img")).toHaveCount(0);
  await expect(page.getByTestId("extensions-runtimes")).toContainText("從未以真實程式測試");
  await expect(page.getByTestId("extensions-skills").getByRole("alert")).toContainText("SKILLS_INVALID");
  await servers.getByText("終端機指令").click();
  await expect(servers.getByText("pados mcp tool approve local-tools read_file", { exact: true })).toBeVisible();
  await expect(servers.getByText("pados mcp tool approve local-tools <TOOL>", { exact: true })).toBeVisible();
  expect(requests.filter((request) => request.method() !== "GET")).toHaveLength(0);
});

test("leads to the approval of a proposed call", async ({ page }) => {
  await openExtensions(page);
  await page.getByTestId("extensions-steps").getByRole("button", { name: "開啟核准" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "擴充功能" })).toHaveCount(0);
});

test("fits a phone in both languages, with every part open", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await openExtensions(page);
  for (const summary of await page.getByTestId("extensions").locator("summary").all()) await summary.click();
  expect(await overflow(page)).toBeLessThanOrEqual(0);
  await page.getByRole("button", { name: "English", exact: true }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Extensions" })).toBeVisible();
  expect(await overflow(page)).toBeLessThanOrEqual(0);
});
