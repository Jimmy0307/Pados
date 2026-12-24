import { test, expect, type Page } from "@playwright/test";
import { openPage } from "./navigation";

// Mocked API: a person sees the whole text of an approval, with its last lines that name the other computers, wherever it is decided.
const projectId = "325f8168-efec-4818-99ac-b00a03d6accd";
const approvalId = "aaaaaaaa-0000-4000-8000-000000000001";
const device = `lcn-0123456789abcdef0123 certificate sha256 ${"0a1b2c3d".repeat(8)}`;
const summary = `${"One step of the plan. ".repeat(130)}\nIf this computer has no ready model, the text may be sent to another computer: Second computer.\nother computers allowed (LOCAL_FIRST): ${device}`;
const decision = (kind: string): Record<string, unknown> => ({ id: `approval:${kind}`, kind, where: "CONTROL_CENTER", project_id: projectId, project_name: "Synthetic",
  goal_id: null, approval_id: approvalId, request_id: null, version: 1, created_at: "2026-12-24T00:00:00+00:00", title: `Decide ${kind}`, evidence: { summary, steps: [], left_out: [], request_text: null } });

async function openDecisions(page: Page): Promise<void> {
  await page.route("**/api/**", (route) => route.fulfill({ json: {} }));
  await page.route("**/api/projects", (route) => route.fulfill({ json: { projects: [] } }));
  await page.route("**/api/mission-control", (route) => route.fulfill({ json: { projects: [], projection_only: true, authority: "PADOS",
    system_health: { alive: true, configured: true, usable: true, ready: true, degraded: false, blocked: false, state: "ready", checks: [] } } }));
  await page.route("**/control/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/control/projects") return route.fulfill({ json: { projects: [{ id: projectId, name: "Synthetic" }] } });
    if (path === "/control/decisions") return route.fulfill({ json: { items: [decision("PLAN"), decision("APPROVAL")], truncated: false } });
    if (path === `/control/approvals/${approvalId}`) return route.fulfill({ json: { status: "ok", approval: { id: approvalId, project_id: projectId, status: "PENDING",
      version: 1, proposal_summary: summary, subject_kind: null, subject_json: null, expires_at: null } } });
    return route.fulfill({ json: {} });
  });
  await page.goto("/operator.html");
  await openPage(page, "decisions");
  await page.locator("input[name=control-token]").fill("synthetic-control-value");
  await page.getByRole("button", { name: "使用 token" }).click();
}

test("the queue and the review show the whole text and the device at 390 px, and the dialog keeps the device", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 800 });
  await openDecisions(page);
  const texts = page.getByTestId("plan-approval");
  await expect(texts).toHaveCount(2);
  for (const text of await texts.all()) {
    expect(await text.textContent()).toBe(summary);
    // nothing is hidden behind a scroll bar of the box itself
    expect(await text.evaluate((node) => [node.scrollHeight - node.clientHeight, node.scrollWidth - node.clientWidth])).toEqual([0, 0]);
  }
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await page.getByRole("button", { name: "細節與修改" }).first().click();
  const review = page.locator(".control-summary");
  expect(await review.textContent()).toBe(summary);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  const asked = page.waitForEvent("dialog");
  const click = page.locator(".control-review button").first().click();
  const dialog = await asked;
  expect(dialog.message()).toContain(device);
  await dialog.dismiss();
  await click;
});
