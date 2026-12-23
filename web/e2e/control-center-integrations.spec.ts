import { test, expect, type Page, type Request } from "@playwright/test";

// Mocked API: the 外部整合 (External integrations) page. It reads one route and writes nothing, a template is filled in
// inside the page only, nothing is shown as passed, and the page fits a phone in both languages.
const paired = { enabled: true, authenticated: true, device_id: "dev_0123456789abcdef", device_label: "Test browser", auth_method: "device_pairing",
  expires_at: "2026-12-24T10:00:00Z", idle_expires_at: "2026-12-23T12:00:00Z", csrf_token: "synthetic-csrf-value", providers: [] };
const longPath = "tests/identity/oidc/test_oidc_flow.py::test_entra_pinned_tenant_sign_in_issues_an_oidc_actor_session";
const base = { live: "NOT_LIVE_VALIDATED", evidence: [longPath], runbook: "docs/identity/OIDC_SETUP.md", edited_on: null };
const field = (name: string, pattern: string, value = "") => ({ name, example: "00000000-example", pattern, value });
const integrations = [
  { ...base, integration_id: "entra", label: "SIMULATED_PASS", state: "INVALID", acceptance: "python scripts/acceptance/external_acceptance.py oidc --provider entra",
    entries: [{ entry_id: "PADOS_IDENTITY_OIDC_CONFIG", state: "INVALID", code: "OIDC_CONFIG_INVALID", reason: "schema", missing: [], facts: {} }],
    fields: [field("tenant", "[0-9a-f-]{8,36}"), field("client_id", "[!-~]{1,256}")],
    templates: [{ template_id: "oidc.json", format: "json", text: '{\n  "tenant": "<tenant>",\n  "client_id": "<client_id>"\n}' }] },
  { ...base, integration_id: "gateway", label: "SIMULATED_PASS", state: "CONFIGURED", edited_on: "providers", acceptance: "python scripts/acceptance/external_acceptance.py gateway --provider company-gateway",
    entries: [{ entry_id: "company-gateway", state: "CONFIGURED", code: null, reason: null, missing: [], facts: { host: "a-very-long-host-name-of-a-company-gateway.region-1.corp.example.com", stand_in: true, may_send_text: false } }],
    fields: [], templates: [] },
  { ...base, integration_id: "clamav", label: "ADAPTER_READY", state: "NOT_CONFIGURED", acceptance: "python scripts/acceptance/external_acceptance.py clamav",
    entries: [{ entry_id: "knowledge", state: "NOT_CONFIGURED", code: null, reason: null, missing: [{ code: "SETTING_NOT_SET", name: "PADOS_KNOWLEDGE_MALWARE_SCANNER" }], facts: {} }],
    fields: [field("scanner_program", "/.{1,300}")], templates: [{ template_id: "settings", format: "env", text: "PADOS_KNOWLEDGE_MALWARE_SCANNER=clamav:<scanner_program>" }] },
];

async function openIntegrations(page: Page): Promise<Request[]> {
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
  await page.route("**/control/integrations", (route) => {
    requests.push(route.request());
    return route.fulfill({ json: { status: "ok", runbook: "docs/operations/EXTERNAL_ACCEPTANCE_RUNBOOK.md", integrations } });
  });
  await page.goto("/operator.html");
  await page.getByRole("button", { name: "Control Center" }).click();
  await openPage(page, "外部整合");
  await expect(page.getByRole("heading", { level: 1, name: "外部整合" })).toBeVisible();
  return requests;
}

async function openPage(page: Page, name: string): Promise<void> {
  const menu = page.locator(".nav-menu"); // on a narrow screen the pages are behind it
  if (await menu.isVisible()) await menu.click();
  await page.getByRole("navigation", { name: "控制中心導覽" }).getByRole("button", { name, exact: true }).click();
}

const overflow = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

test("says what is refused, set up or missing, and shows nothing as passed", async ({ page }) => {
  const requests = await openIntegrations(page);
  await expect(page.getByTestId("integration-entra").getByRole("alert")).toContainText("OIDC_CONFIG_INVALID");
  await expect(page.getByTestId("integration-clamav")).toContainText("PADOS_KNOWLEDGE_MALWARE_SCANNER");
  await expect(page.getByTestId("integration-gateway")).toContainText("不代表已證實可用");
  await expect(page.locator('[data-code="NOT_LIVE_VALIDATED"]')).toHaveText(["未經真實測試", "未經真實測試", "未經真實測試"]);
  await expect(page.getByTestId("integrations").locator(".control-status-ok")).toHaveCount(0);
  expect(await overflow(page)).toBeLessThanOrEqual(0);
  expect(requests.filter((request) => request.method() !== "GET")).toHaveLength(0);
});

test("fills a template in the page only, and keeps the mark of a wrong value", async ({ page }) => {
  const requests = await openIntegrations(page);
  const before = requests.length;
  const card = page.getByTestId("integration-entra");
  await card.getByText("要撰寫的設定").click();
  await card.locator("input[name=entra-tenant]").fill("0f0f0f0f-1111");
  await card.locator("input[name=entra-client_id]").fill("two words");
  const template = card.locator("pre").first();
  await expect(template).toContainText('"tenant": "0f0f0f0f-1111"');
  await expect(template).toContainText('"client_id": "<client_id>"');
  await expect(card.locator("input[name=entra-client_id]")).toHaveAttribute("aria-invalid", "true");
  await expect(card.locator("input:not([type=text])")).toHaveCount(0);
  expect(requests).toHaveLength(before); // nothing typed here leaves the page
});

test("is linked from the settings, and links to the page that edits connections", async ({ page }) => {
  await openIntegrations(page);
  await page.route("**/control/settings", (route) => route.fulfill({ status: 503, json: { detail: "SYNTHETIC" } }));
  await openPage(page, "設定");
  await page.getByRole("main").getByRole("button", { name: /外部整合/ }).click();
  await page.getByTestId("integration-gateway").getByRole("button", { name: "開啟「AI 模型與連線」" }).click();
  await expect(page.getByRole("heading", { level: 1, name: /模型與連線/ })).toBeVisible();
});

test("fits a phone in both languages, with every part open", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await openIntegrations(page);
  for (const summary of await page.getByTestId("integrations").locator("summary").all()) await summary.click();
  expect(await overflow(page)).toBeLessThanOrEqual(0);
  await page.getByRole("button", { name: "English", exact: true }).click();
  await expect(page.getByRole("heading", { level: 1, name: "External integrations" })).toBeVisible();
  expect(await overflow(page)).toBeLessThanOrEqual(0);
});
