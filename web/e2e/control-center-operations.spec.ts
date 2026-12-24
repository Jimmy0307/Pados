import { test, expect, type Page, type Request } from "@playwright/test";

// Mocked API: the 維運 (Operations) page. A paired browser sees the cleanup preview and the command, and no delete button;
// the control token confirms exactly the previewed plan; a section that fails keeps the others and offers a retry.
const csrf = "synthetic-csrf-value";
const paired = { enabled: true, authenticated: true, device_id: "dev_0123456789abcdef", device_label: "Test browser", auth_method: "device_pairing",
  expires_at: "2026-12-24T10:00:00Z", idle_expires_at: "2026-12-23T12:00:00Z", csrf_token: csrf, providers: [] };
const pairingOff = { enabled: false, authenticated: false, providers: [] };
const hash = "ab".repeat(32);
const at = "2026-12-23T01:00:00+00:00";
const plan = { generated_at: at, expires_at: "2026-12-23T01:15:00+00:00", plan_hash: hash, items: 2, bytes: 3072, truncated: false,
  classes: [{ class: "runtime_logs", items: 2, bytes: 3072 }, { class: "runtime_cache", items: 0, bytes: 0 }, { class: "restore_leftovers", items: 0, bytes: 0 }],
  files: [{ class: "runtime_logs", name: "api-old.err.log", bytes: 1024, age_seconds: 9 }, { class: "runtime_logs", name: "api-old.out.log", bytes: 2048, age_seconds: 9 }],
  files_not_listed: 0, windows_seconds: { r0: 604800, r1: 2592000 }, never: [] };
const event = (seq: number, type: string, outcome = "SUCCEEDED") => ({ seq, occurred_at: at, event_type: type, outcome, reason: outcome === "REFUSED" ? "PAIRING_CODE_INVALID" : null,
  subject_kind: "DEVICE", subject_id: "dev_0123456789abcdef", provider_id: null, surface: "LOCAL", occurrences: outcome === "REFUSED" ? 7 : 1 });

type Server = { session: Record<string, unknown>; requests: Request[]; planGone: boolean; backupsDown: boolean };

async function openOperations(page: Page, server: Server): Promise<void> {
  await page.route("**/api/**", (route) => route.fulfill({ json: {} }));
  await page.route("**/api/projects", (route) => route.fulfill({ json: { projects: [] } }));
  await page.route("**/api/projects?*", (route) => route.fulfill({ json: { projects: [], pagination: { total: 0 } } }));
  await page.route("**/api/decision-inbox", (route) => route.fulfill({ json: { count: 0, items: [] } }));
  await page.route("**/api/mission-control", (route) => route.fulfill({ json: { projects: [], projection_only: true, authority: "X",
    system_health: { alive: true, configured: true, usable: true, ready: true, degraded: false, blocked: false, state: "ready", checks: [] } } }));
  await page.route("**/identity/v1/session", (route) => route.fulfill({ json: server.session }));
  await page.route("**/control/operations/**", (route) => {
    const request = route.request();
    const url = new URL(request.url());
    server.requests.push(request);
    const reply = (json: unknown, status = 200) => route.fulfill({ status, json });
    const name = url.pathname.replace("/control/operations/", "");
    if (name === "health") return reply({ status: "ok", health: { status: "DEGRADED", version: "9.9", checks: [
      { name: "operational_database", required: true, status: "OK", reason: null, latency_ms: 3 },
      { name: "learning_outcome_store", required: false, status: "FAILED", reason: "LEARNING_STORE_UNREADABLE", latency_ms: null }] } });
    if (name === "summary") return reply({ status: "ok", logs: { directory: "/synthetic/logs", max_bytes: 10485760, max_files: 5, limit_per_component_bytes: 52428800,
      components: [{ component: "api", files: 2, bytes: 2048 }], earlier_files: 2, settings: ["PADOS_LOG_DIR", "PADOS_LOG_MAX_BYTES", "PADOS_LOG_FILES"] },
      metrics: { endpoint: "/metrics", format: "Prometheus text 0.0.4", declared: 9, samples: 12, rejected: 0 } });
    if (name === "storage") return reply({ status: "ok", policy_status: "DEFAULTS", projects: [{ project_id: "p1", name: "Synthetic", document_bytes: 2048, evidence_bytes: 1024,
      used_bytes: 3072, budget_bytes: 1024, state: "OVER_BUDGET" }], evidence_without_known_job_bytes: 0, truncated: false,
      model_caches: [{ cache: "ollama", source: "GET /api/tags", status: "NOT_RUNNING", bytes: null }] });
    if (name === "storage/duplicates") return reply({ status: "ok", files_compared: 4, complete: true, groups_found: 1, extra_bytes: 512, groups: [] });
    if (name === "storage/cleanup" && request.method() === "POST") {
      if (server.planGone) return reply({ error: { schema_version: "pados.error.v1", code: "STORAGE_PLAN_CHANGED", message: "x", retryable: false, request_id: "srv-9", write_occurred: "NO" } }, 409);
      return reply({ status: "ok", result: { deleted: 2, bytes_freed: 3072, not_deleted: [] } });
    }
    if (name === "storage/cleanup") return reply({ status: "ok", plan });
    if (name === "backups") return server.backupsDown ? reply({ detail: "DATABASE_UNAVAILABLE" }, 503)
      : reply({ status: "ok", directory: "/synthetic/backups", cold_storage_configured: false, listing: { status: "OK", truncated: false, unfinished: [],
        sets: [{ name: "sealed.padosbak", kind: "ENCRYPTED", bytes: 4096, modified_at: at }, { name: "plain", kind: "PLAIN", bytes: 2048, modified_at: at }] } });
    if (name.endsWith("/verify")) return reply({ status: "ok", check: name.includes("sealed")
      ? { name: "sealed.padosbak", kind: "ENCRYPTED", result: "HEADER_READABLE", content_checked: false }
      : { name: "plain", kind: "PLAIN", result: "VERIFIED", content_checked: true } });
    if (url.searchParams.get("before")) return reply({ status: "ok", available: true, events: [event(1, "DEVICE_PAIRED")], waiting_bytes: 0, next_before: null });
    const wanted = url.searchParams.get("outcome");
    const events = [event(3, "SESSION_CREATED"), event(2, "DEVICE_PAIRED", "REFUSED")].filter((row) => !wanted || row.outcome === wanted);
    return reply({ status: "ok", available: true, events, waiting_bytes: 0, next_before: wanted ? null : 2 });
  });
  await page.goto("/operator.html");
  await page.getByRole("button", { name: "Control Center" }).click();
  const menu = page.locator(".nav-menu"); // on a narrow screen the pages are behind it
  if (await menu.isVisible()) await menu.click();
  await page.getByRole("navigation", { name: "控制中心導覽" }).getByRole("button", { name: "維運 (Operations)" }).click();
}

const fresh = (session: Record<string, unknown>): Server => ({ session, requests: [], planGone: false, backupsDown: false });

test("a paired browser reads every section, gets the cleanup command, and has no way to delete", async ({ page }) => {
  const server = fresh(paired);
  await openOperations(page, server);
  await expect(page.getByRole("heading", { level: 1, name: "維運" })).toBeVisible();
  await expect(page.getByTestId("ops-health").locator('[data-code="LEARNING_STORE_UNREADABLE"]')).toHaveText("無法讀取學習紀錄");
  await expect(page.getByTestId("ops-storage").locator('[data-code="OVER_BUDGET"]')).toHaveText("超過預算");
  await expect(page.getByTestId("ops-logs")).toContainText("/synthetic/logs");
  await expect(page.getByTestId("ops-metrics")).toContainText("Prometheus text 0.0.4");
  const cleanup = page.getByTestId("ops-cleanup");
  await expect(cleanup).toContainText(`pados storage cleanup --confirm ${hash} --at "${at}"`);
  await expect(cleanup.getByRole("button")).toHaveCount(0);
  await page.getByRole("button", { name: "尋找重複的檔案" }).click();
  await expect(page.getByTestId("ops-duplicates")).toContainText("1 組內容相同");
  expect(server.requests.filter((request) => request.method() !== "GET")).toHaveLength(0);
});

test("the control token deletes exactly the previewed plan, only after the checkbox", async ({ page }) => {
  const server = fresh(pairingOff);
  await openOperations(page, server);
  await page.locator("input[name=control-token]").fill("synthetic-control-value");
  await page.getByRole("button", { name: "使用 token" }).click();
  const cleanup = page.getByTestId("ops-cleanup");
  const remove = cleanup.getByRole("button", { name: "刪除這 2 個檔案" });
  await expect(remove).toBeDisabled();
  await cleanup.getByRole("checkbox").check();
  await remove.click();
  await expect(cleanup).toContainText("已刪除 2 個檔案");
  const posts = server.requests.filter((request) => request.method() === "POST");
  expect(posts).toHaveLength(1);
  expect(posts[0].postDataJSON()).toEqual({ plan_hash: hash, generated_at: at });
  // After the answer the next deletion needs the checkbox again.
  server.planGone = true;
  await expect(remove).toBeDisabled();
  await cleanup.getByRole("checkbox").check();
  await remove.click();
  await expect(cleanup.getByRole("alert")).toContainText("未刪除任何東西");
});

test("backups are checked here and made in the terminal; no passphrase field exists", async ({ page }) => {
  await openOperations(page, fresh(paired));
  const backups = page.getByTestId("ops-backups");
  await backups.getByRole("button", { name: "檢查 plain" }).click();
  await expect(backups).toContainText("所有檔案皆與校驗碼相符");
  await backups.getByRole("button", { name: "檢查 sealed.padosbak" }).click();
  await expect(backups).toContainText('pados backup --verify "/synthetic/backups/sealed.padosbak"');
  await expect(backups).toContainText("--encrypt --recovery-key");
  await backups.getByRole("checkbox").uncheck();
  await expect(backups).not.toContainText("--encrypt");
  await expect(backups.locator("input:not([type=checkbox])")).toHaveCount(0);
});

test("one failing section says so and can be retried while the rest stays", async ({ page }) => {
  const server = fresh(paired);
  server.backupsDown = true;
  await openOperations(page, server);
  const backups = page.getByTestId("ops-backups");
  await expect(backups.getByRole("alert")).toBeVisible();
  await expect(page.getByTestId("ops-health").locator('[data-code="operational_database"]')).toHaveText("PADOS 資料庫");
  server.backupsDown = false;
  await backups.getByRole("button", { name: "再試一次" }).click();
  await expect(backups).toContainText("sealed.padosbak");
});

test("the audit is filtered by the server and paged; the page fits a phone in both languages", async ({ page }) => {
  const server = fresh(paired);
  await page.setViewportSize({ width: 390, height: 844 });
  await openOperations(page, server);
  const audit = page.getByTestId("ops-audit");
  await expect(audit.locator('td [data-code="SESSION_CREATED"]').first()).toHaveText("已建立工作階段");
  await audit.getByRole("button", { name: "較早的紀錄" }).click();
  await expect(audit.locator("tbody tr")).toHaveCount(1);
  await audit.locator("select[name=audit-outcome]").selectOption("REFUSED");
  await expect(audit.locator('td [data-code="PAIRING_CODE_INVALID"]').first()).toHaveText("配對碼未被接受");
  await expect(audit).toContainText("7 次");
  const last = new URL(server.requests[server.requests.length - 1].url());
  expect(last.searchParams.get("outcome")).toBe("REFUSED");
  expect(last.searchParams.get("before")).toBeNull();
  const overflow = () => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(await overflow()).toBeLessThanOrEqual(0);
  await page.getByRole("button", { name: "English", exact: true }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Operations" })).toBeVisible();
  expect(await overflow()).toBeLessThanOrEqual(0);
});
