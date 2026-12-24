import { test, expect, type Page } from "@playwright/test";
import { enterControlToken, readLive } from "./live-access";
import { mockPairedSession } from "./paired-session";
import { openPage } from "./navigation";

// Mocked projection: verifies only the minimal compute-node view in Mission Control.
const base = {
  projects: [], projection_only: true, authority: "PADOS_POSTGRESQL_AND_PROJECT_REGISTRY",
  system_health: { alive: true, configured: true, usable: true, ready: true, degraded: false, blocked: false, state: "ready", checks: [] },
};
const computeNodes = {
  status: "COMPUTE_NODES_CONFIGURED", projection_only: true,
  nodes: [{ node_id: "lcn-0123456789abcdef0123", node_name: "windows-dev-node", state: "ONLINE", stale: false, authorized: true,
    platform: "WINDOWS", architecture: "amd64", capabilities: ["LOCAL_INFERENCE"],
    models: [{ model_id: "ollama/local-model@abc123def456", availability: "AVAILABLE" }],
    current_load: { running: 1, queued: 0, max_concurrent_jobs: 1, max_queue_depth: 2 },
    last_successful_check: "2026-09-30T00:00:00+00:00",
    last_execution: { run_id: "9b7c1a52-0000-4000-8000-00000000abcd", model_id: "m", status: "SUCCEEDED", finished_at: "x" },
    execution_class: "LOCAL" },
  { node_id: "lcn-ffffffffffffffffffff", node_name: "offline-node", state: "OFFLINE", stale: false, authorized: true,
    capabilities: [], models: [], execution_class: "LOCAL", reason: "NODE_OFFLINE" },
  { node_id: "lcn-eeeeeeeeeeeeeeeeeeee", node_name: "old-check-node", state: "ONLINE", stale: true, authorized: true,
    capabilities: [], models: [], execution_class: "LOCAL", reason: "PROBE_STALE" }],
};

async function open(page: Page, withNodes: boolean) {
  await page.route("**/api/**", (route) => route.fulfill({ json: {} }));
  await mockPairedSession(page);
  await page.route("**/api/projects", (route) => route.fulfill({ json: { projects: [] } }));
  await page.route("**/api/mission-control", (route) => route.fulfill({ json: withNodes ? { ...base, compute_nodes: computeNodes } : base }));
  await page.goto("/operator.html");
  await openPage(page, "mission");
  await expect(page.getByRole("heading", { name: "Mission Control" })).toBeVisible();
}

test("Mission Control shows registered nodes, state, platform, models, load, last check/execution and reasons", async ({ page }) => {
  await open(page, true);
  const card = page.getByRole("region", { name: "本機運算節點" });
  await expect(card.getByText("windows-dev-node")).toBeVisible();
  await expect(card.getByText("WINDOWS amd64 · 在這台電腦上 · LOCAL_INFERENCE")).toBeVisible();
  await expect(card.getByText("模型：ollama/local-model@abc123def456 (可使用)")).toBeVisible();
  await expect(card.getByText("負載 執行中 1/1，排隊中 0")).toBeVisible();
  await expect(card.getByText(/上次執行 9b7c1a52/)).toBeVisible();
  await expect(card.locator('[data-code="OFFLINE"]')).toHaveText("離線");
  await expect(card.locator('[data-code="NODE_OFFLINE"]')).toHaveText("這台電腦沒有回應");
  // The third node was online at a check that is too old by now: the panel does not say that it is online.
  await expect(card.locator('[data-code="ONLINE"]')).toHaveCount(1);
  await expect(card.locator('[data-code="UNKNOWN"]')).toHaveText("未知");
  await expect(card.locator('[data-code="PROBE_STALE"]')).toHaveText("上次檢查已太久，無法得知這台電腦現在的狀態");
});

test("without registered nodes Mission Control is unchanged", async ({ page }) => {
  await open(page, false);
  await expect(page.getByRole("heading", { name: "系統健康狀態 · 就緒" })).toBeVisible();
  await expect(page.getByRole("region", { name: "本機運算節點" })).toHaveCount(0);
});

test("live: registered node renders from the running PADOS API without changing Core health", async ({ page }) => {
  test.skip(process.env.PADOS_E2E_LIVE !== "ready", "requires a live PADOS API with PADOS_COMPUTE_NODES_CONFIG");
  const live = await readLive<any>(page, "/api/mission-control");
  expect(live.compute_nodes?.nodes?.length, "registered compute nodes").toBeGreaterThan(0);
  await page.goto("/operator.html");
  await openPage(page, "mission");
  await enterControlToken(page);
  await expect(page.locator(`h2[title="${live.system_health.state.toUpperCase()}"]`).filter({ hasText: "系統健康狀態 · " })).toBeVisible();
  const card = page.getByRole("region", { name: "本機運算節點" });
  for (const node of live.compute_nodes.nodes) {
    await expect(card.getByText(node.node_name || node.node_id, { exact: true })).toBeVisible();
  }
});
