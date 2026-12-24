// SPDX-License-Identifier: AGPL-3.0-only
// A synthetic, paired Control Center for the shell's own specs: one project with a goal; every other route answers 404.
import type { Page } from "@playwright/test";

export const projectId = "11111111-1111-4111-8111-111111111111";
export const pairedSession = { enabled: true, authenticated: true, device_id: "dev_1", device_label: "Test", auth_method: "PAIRING", csrf_token: "synthetic-csrf",
  created_at: "2026-12-24T00:00:00Z", idle_expires_at: "2026-12-25T00:00:00Z", absolute_expires_at: "2026-12-30T00:00:00Z", providers: [] };
const goal = { id: "g1", root_id: "g1", project_id: projectId, version: 1, status: "ACTIVE", closed: false, objective: "Ship the guide", desired_outcomes: [],
  success_criteria: ["done"], constraints: [], risk_level: "LOW", confirmed: true, created_at: "2026-12-24T00:00:00Z" };
const health = { alive: true, configured: true, usable: true, ready: true, degraded: false, blocked: false, state: "ready", checks: [] };

/** The server's answer about security keys; ``origin`` is where they can be used. */
export const keyList = (keys: readonly object[] = [], more: object = {}): object => ({ keys, elsewhere: [], confirm_with: "TERMINAL", origin: `http://localhost:${Number(process.env.PADOS_WEB_PORT || 5173)}`, rp_id: "localhost", localhost_ours: true, ...more });

export type ShellOptions = { paired?: boolean; projects?: boolean };

/** Routes only; the spec opens the page. */
export async function mockShell(page: Page, { paired = true, projects = true }: ShellOptions = {}): Promise<void> {
  const list = projects ? [{ id: projectId, name: "Synthetic", status: "active" }] : [];
  await page.route("**/api/**", (route) => route.fulfill({ json: { projects: [], runs: [], events: [], memories: [], items: [], batches: [], documents: [], tables: [],
    count: 0, projection_only: true, authority: "PADOS", system_health: health, pagination: { total: 0 } } }));
  await page.route("**/api/health", (route) => route.fulfill({ json: { status: "ok", checks: [{ name: "database", status: "ok" }], metrics: { projects: 1, memories: 0 }, database: { name: "synthetic" }, system_health: health } }));
  await page.route("**/api/database/overview", (route) => route.fulfill({ json: { data_map: [], tables: [], database: { name: "synthetic" } } }));
  await page.route("**/control/**", (route) => route.fulfill({ status: 404, json: { detail: "NOT_FOUND" } }));
  await page.route(/\/control\/projects(\?.*)?$/, (route) => route.fulfill({ json: { projects: list } }));
  await page.route("**/control/projects/*/goals", (route) => route.fulfill({ json: { status: "ok", goals: projects ? [goal] : [] } }));
  await page.route("**/control/models", (route) => route.fulfill({ json: { models: [], runtimes: {}, authorizations: { status: "ok", registrations: [] } } }));
  await page.route("**/control/model-measurements", (route) => route.fulfill({ json: { measurement: null } }));
  await page.route("**/control/model-downloads", (route) => route.fulfill({ json: { downloads: [{ id: "d1", kind: "OLLAMA", name: "small-vision:1b", source: "https://registry.example", digest: "a".repeat(64), licence: "MIT",
    size_bytes: 1000, done_bytes: 400, state: "INTERRUPTED", code: "DOWNLOAD_INTERRUPTED", updated_at: "2026-12-24T00:00:00Z" }] } }));
  await page.route("**/control/picture-features", (route) => route.fulfill({ json: { features: {
    CHAT_PICTURES: { state: "NOT_HERE", code: "NO_LOCAL_MODEL_SEES_PICTURES", with: [] }, PICTURE_DRAFTS: { state: "NOT_HERE", code: "NO_LOCAL_MODEL_SEES_PICTURES", with: [] },
    OLLAMA_DOWNLOADS: { state: "WORKS", code: null, with: [] }, FILE_DOWNLOADS: { state: "WORKS", code: null, with: [], folder: "~/models" }, MAKE_PICTURES: { state: "NOT_HERE", code: "NO_IMAGE_PROVIDER", with: [] } } } }));
  await page.route("**/identity/v1/session", (route) => route.fulfill({ json: paired ? pairedSession : { enabled: true, authenticated: false, providers: [] } }));
  await page.route("**/identity/v1/keys", (route) => route.fulfill({ json: keyList() }));
  await page.route("**/identity/v1/devices", (route) => route.fulfill({ json: { devices: [] } }));
}
