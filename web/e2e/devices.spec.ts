import { test, expect, type Page, type Request } from "@playwright/test";

// Mocked API: the page of the owner's other computers. The real path (second process, TLS, PostgreSQL) is covered by
// tests/integration/test_device_live_postgres.py.
const projectId = "325f8168-efec-4818-99ac-b00a03d6accd";
const at = "2026-12-24T00:00:00+00:00";
const second = { node_id: "lcn-0123456789abcdef0123", name: "Second computer", address: "https://192.168.1.20:8765", encrypted: true, authorized: true,
  projects: [projectId], allowed_models: ["ollama/m@1"], highest_classification: "INTERNAL", state: "ONLINE", reasons: [], last_checked: at, last_seen: at,
  platform: "LINUX", capabilities: ["SUMMARIZATION"], models: [{ model_id: "ollama/m@1", availability: "READY" }], load: { running: 1, queued: 0 },
  measured_resources: { measured_at: at, logical_cores: 8, ram_total_mb: 32768, ram_available_mb: 16384, gpu_status: "OK", gpus: [{ name: "GPU", vram_total_mb: 8192, vram_free_mb: 4096 }] }, last_receipt: null };
const third = { ...second, node_id: "lcn-ffffffffffffffffffff", name: "Third computer", authorized: false, projects: [], state: "STALE", measured_resources: null };
const waiting = { work_id: "8a0cbb3e-0d77-4a53-8b9e-0c1f0c8f0001", kind: "WORKER_JOB", node_id: second.node_id, node_name: second.name, model_id: "ollama/m@1", project_id: projectId,
  state: "WAITING_DEVICE", created_at: at, updated_at: at, waiting_since: at, code: "NODE_OFFLINE", receipt_hash: null, can_cancel: true };

async function openDevices(page: Page, view: { devices: unknown[]; work: unknown[] }): Promise<Request[]> {
  const writes: Request[] = [];
  await page.route("**/api/**", (route) => route.fulfill({ json: {} }));
  await page.route("**/api/projects", (route) => route.fulfill({ json: { projects: [] } }));
  await page.route("**/api/mission-control", (route) => route.fulfill({ json: { projects: [], projection_only: true, authority: "PADOS",
    system_health: { alive: true, configured: true, usable: true, ready: true, degraded: false, blocked: false, state: "ready", checks: [] } } }));
  await page.route("**/control/**", (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (request.method() !== "GET") writes.push(request);
    if (path === "/control/projects") return route.fulfill({ json: { projects: [{ id: projectId, name: "Synthetic" }] } });
    if (path === "/control/devices") return route.fulfill({ json: { ...view, rule: null, wait_seconds: 300 } });
    return route.fulfill({ json: {} });
  });
  await page.goto("/operator.html");
  await page.getByRole("button", { name: "Control Center" }).click();
  const menu = page.locator(".nav-menu");
  if (await menu.isVisible()) await menu.click();
  await page.getByRole("navigation", { name: "控制中心導覽" }).getByRole("button", { name: "裝置", exact: true }).click();
  await page.locator("input[name=control-token]").fill("synthetic-control-value");
  await page.getByRole("button", { name: "使用 token" }).click();
  return writes;
}

test("a lost connection is said plainly and the waiting work can be cancelled", async ({ page }) => {
  const writes = await openDevices(page, { devices: [second, third], work: [waiting] });
  await expect(page.getByTestId(`device-${second.node_id}`)).toContainText("Synthetic");
  await expect(page.getByTestId(`device-${second.node_id}`)).toContainText("16.0");
  const job = page.getByTestId("device-job");
  await expect(job).toContainText("連線中斷，等待裝置");
  await job.getByRole("button", { name: "取消這項工作" }).click();
  await expect.poll(() => writes.map((item) => new URL(item.url()).pathname)).toEqual([`/control/jobs/${waiting.work_id}/cancel`]);
});

test("a device is authorized at the terminal, and taking that back asks first", async ({ page }) => {
  const writes = await openDevices(page, { devices: [second, third], work: [] });
  const other = page.getByTestId(`device-${third.node_id}`);
  await expect(other.getByTestId("device-state")).toHaveText("近期未檢查");
  await expect(other.getByTestId("device-authorize")).toContainText(`pados node authorize ${third.node_id} --project ${projectId}`);
  await expect(other.getByRole("button", { name: "收回授權" })).toHaveCount(0);
  page.once("dialog", (dialog) => void dialog.dismiss());
  await page.getByTestId(`device-${second.node_id}`).getByRole("button", { name: "收回授權" }).click();
  expect(writes).toHaveLength(0);
  page.once("dialog", (dialog) => void dialog.accept());
  await page.getByTestId(`device-${second.node_id}`).getByRole("button", { name: "收回授權" }).click();
  await expect.poll(() => writes.map((item) => new URL(item.url()).pathname)).toEqual([`/control/devices/${second.node_id}/revoke`]);
});

test("the page fits 390 px, with devices and with the first steps", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 800 });
  await openDevices(page, { devices: [second, third], work: [waiting] });
  await expect(page.getByTestId("device-job")).toBeVisible();
  await page.getByTestId("device-add").locator("summary").click();
  await expect(page.getByTestId("device-add")).toContainText("pados node add");
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
});
