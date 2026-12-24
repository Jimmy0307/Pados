import { expect, test, type Page, type Request } from "@playwright/test";
import { mockShell } from "./shell-fixture";

// Mocked API: measuring, registering and revoking on the Models page. The server's own refusals are covered by
// tests/local_intelligence/test_model_measurements_page.py.
const ref = `ollama/tiny:1b@sha256:${"a".repeat(64)}`;
const path = (request: Request) => new URL(request.url()).pathname;
const noSideScroll = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
const base = { model: "tiny:1b", digest: "a".repeat(64), loaded: null, profile_id: null, reasons: [], authorized_by: [], authority: "", explanation: "", provider_id: "ollama-local",
  provider_kind: "ollama", provider_name: "Ollama", identity: "RUNTIME_REPORTED", checked_at: null };
const steps = {
  MEASURE: { ...base, model_ref: null, governance: "NOT_MEASURED", next: { step: "MEASURE", command: "pados model measure ollama-local tiny:1b", code: null } },
  REGISTER: { ...base, model_ref: null, governance: "NOT_MEASURED", next: { step: "REGISTER", command: "pados model register ~/r.json --profile-id mcp-12345678", profile_id: "mcp-12345678", code: null } },
  AUTHORIZE: { ...base, model_ref: ref, governance: "MEASURED_NOT_AUTHORIZED", next: { step: "AUTHORIZE", command: `pados model authorize ${ref} --project <project id>`, code: null } },
  READY: { ...base, model_ref: ref, governance: "AUTHORIZED_AND_MEASURED", next: { step: "READY", command: null, code: null } },
} as const;
type World = { step: keyof typeof steps; run: object | null; refuse?: string; writes: Request[]; other?: string; earlier?: string; unfinished?: string[] };
const run = { provider_id: "ollama-local", model: "tiny:1b", state: "RUNNING", stopping: false, phase: "quality", phases_done: 1, phases: 7, answers: 9, code: null, profile_id: null, started_at: "2026-12-24T00:00:00Z", updated_at: "2026-12-24T00:00:00Z" };

const permissionId = (earlier = "0"): string => earlier === "3" ? "0123456789abcdef" : earlier;

async function open(page: Page, world: World, paired = false): Promise<void> {
  await mockShell(page, { paired });
  const allowed = [...(world.step === "READY" ? [ref] : []), ...(world.other ? [world.other] : [])];
  await page.route("**/control/models", (route) => route.fulfill({ json: { models: [{ ...steps[world.step], next: { ...steps[world.step].next, ...(world.step === "REGISTER" ? { earlier_permission: world.earlier ?? "0", earlier_permission_id: permissionId(world.earlier) } : {}) } }], runtimes: {}, authorizations: { status: "OK", registrations: allowed.length
    ? [{ node_id: "n", node_name: "n", authorized: true, max_classification: "INTERNAL", project_ids: ["p1"], allowed_models: allowed }] : [] } } }));
  await page.route("**/control/providers", (route) => route.fulfill({ json: { providers: [] } }));
  await page.route(/\/control\/(model-measurements.*|models\/revoke)$/, (route) => {
    const request = route.request();
    const at = path(request);
    if (request.method() === "GET") return route.fulfill({ json: { measurement: world.run, unfinished_folders: world.unfinished ?? [] } });
    world.writes.push(request);
    if (world.refuse) return route.fulfill({ status: 409, json: { detail: world.refuse, error: { code: world.refuse } } });
    if (at.endsWith("/register")) { world.step = "AUTHORIZE"; return route.fulfill({ json: { registered: { model_ref: ref, earlier_permission: world.earlier ?? "0", add_to_env: [] } } }); }
    if (at.endsWith("/revoke")) { world.step = "AUTHORIZE"; allowed.length = 0; return route.fulfill({ json: { revoked: { model_ref: ref, registrations_changed: 1 } } }); }
    world.run = at.endsWith("/cancel") ? { ...run, state: "CANCELLED" } : run;
    return route.fulfill({ json: { measurement: world.run } });
  });
  await page.goto("/operator.html#/models");
  if (paired) return;
  await page.locator(".control-token-fallback summary").click();
  await page.locator("input[name=control-token]").fill("synthetic-control-value");
  await page.getByRole("button", { name: "使用 token" }).click();
}

test("a model is measured after the page said what that means, shows its progress and can be cancelled", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const world: World = { step: "MEASURE", run: null, writes: [] };
  await open(page, world);
  const card = page.getByTestId("model-card-tiny:1b");
  await card.getByRole("button", { name: "在這裡量測" }).click();
  await expect(card).toContainText("期間會獨占 GPU");
  expect(world.writes).toHaveLength(0);
  await card.getByRole("button", { name: "開始量測" }).click();
  const state = page.getByTestId("measurement");
  await expect(state).toContainText("第 2 部分，共 7 部分，已記錄 9 筆結果。");
  await expect(card.getByRole("button", { name: "在這裡量測" })).toBeDisabled();
  expect(await noSideScroll(page)).toBe(true);
  await state.getByRole("button", { name: "取消量測" }).click();
  await expect(state).toContainText("已由您取消");
  expect(world.writes.map(path)).toEqual(["/control/model-measurements", "/control/model-measurements/cancel"]);
  expect(world.writes[0].postDataJSON()).toEqual({ provider_id: "ollama-local", model: "tiny:1b" });
});

test("a finished measurement is registered, and authorizing stays a command with its reason", async ({ page }) => {
  const world: World = { step: "REGISTER", run: { ...run, state: "DONE", phases_done: 7 }, writes: [] };
  await open(page, world);
  const card = page.getByTestId("model-card-tiny:1b");
  await card.getByRole("button", { name: "註冊這次量測" }).click();
  await expect(page.getByTestId("measurement")).toContainText("這個模型尚未獲得任何專案的授權。");
  await expect(card.getByTestId("authorize-why")).toContainText("必須由本人在終端機確認");
  await expect(card.getByTestId("model-command")).toHaveText(steps.AUTHORIZE.next.command);
  await expect(page.getByRole("button", { name: /授權/ })).toHaveCount(0);
  expect(world.writes.map((item) => item.postDataJSON())).toEqual([{ profile_id: "mcp-12345678", confirmed_permission: "0" }]);
});

for (const [earlier, told] of [["3", "可用於 3 個專案"], ["ALL", "可用於所有專案"]]) {
  test(`registering a model with an earlier permission (${earlier}) asks first`, async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    const world: World = { step: "REGISTER", run: null, writes: [], earlier };
    await open(page, world);
    const card = page.getByTestId("model-card-tiny:1b");
    await card.getByRole("button", { name: "註冊這次量測" }).click();
    await expect(card.getByTestId("earlier-permission")).toContainText(told);
    expect(world.writes).toHaveLength(0);
    expect(await noSideScroll(page)).toBe(true);
    await card.getByRole("button", { name: "註冊並恢復使用" }).click();
    await expect(page.getByTestId("measurement")).toContainText("先前給同一個模型的授權仍然有效");
    expect(world.writes.map((item) => item.postDataJSON())).toEqual([{ profile_id: "mcp-12345678", confirmed_permission: permissionId(earlier) }]);
  });
}

test("an open question about measuring never turns into one about registering", async ({ page }) => {
  const world: World = { step: "MEASURE", run: null, writes: [] };
  await open(page, world);
  const card = page.getByTestId("model-card-tiny:1b");
  await card.getByRole("button", { name: "在這裡量測" }).click();
  world.step = "REGISTER"; // the measurement was finished at the terminal meanwhile
  await page.getByRole("button", { name: "尋找模型" }).click();
  await expect(card.getByRole("button", { name: "註冊這次量測" })).toBeVisible();
  await expect(card.getByTestId("earlier-permission")).toHaveCount(0);
  expect(world.writes).toHaveLength(0);
});

test("folders without a result are named and not removed from here", async ({ page }) => {
  await open(page, { step: "MEASURE", run: null, writes: [], unfinished: ["ollama-local--tiny_1b--20261224T010203Z"] });
  const folders = page.getByTestId("unfinished-folders");
  await folders.getByText("沒有完成結果的資料夾：1 個").click();
  await expect(folders).toContainText("ollama-local--tiny_1b--20261224T010203Z");
  await expect(folders.getByRole("button")).toHaveCount(0);
});

test("an authorization is taken away after a question, also one that no card shows", async ({ page }) => {
  const world: World = { step: "READY", run: null, writes: [], other: "enterprise_gateway/x@sha256:bb" };
  await open(page, world);
  const other = page.getByTestId("other-authorizations");
  await other.getByText("enterprise_gateway/x@sha256:bb").first().click();
  await expect(other.getByRole("button", { name: "撤銷授權" })).toBeVisible();
  const card = page.getByTestId("model-card-tiny:1b");
  await card.locator("summary").click();
  await card.getByRole("button", { name: "撤銷授權" }).click();
  expect(world.writes).toHaveLength(0);
  await card.getByRole("button", { name: "立即撤銷" }).click();
  await expect(page.getByTestId("measurement")).toContainText("已不再獲得任何專案的授權");
  expect(world.writes.map((item) => [path(item), item.postDataJSON()])).toEqual([["/control/models/revoke", { model_ref: ref }]]);
});

test("a refusal is explained, and a stopped measurement is not shown as running", async ({ page }) => {
  await open(page, { step: "MEASURE", run: { ...run, state: "INTERRUPTED" }, refuse: "MEASUREMENT_NEEDS_A_FREE_GPU", writes: [] });
  const state = page.getByTestId("measurement");
  await expect(state).toContainText("因 PADOS 結束而中斷");
  const card = page.getByTestId("model-card-tiny:1b");
  await card.getByRole("button", { name: "在這裡量測" }).click();
  await card.getByRole("button", { name: "開始量測" }).click();
  await expect(state.getByRole("alert")).toContainText("量測需要獨占");
});

test("a paired browser watches and gets the commands, not buttons that would be refused", async ({ page }) => {
  await open(page, { step: "MEASURE", run, writes: [] }, true);
  await expect(page.getByTestId("measurement")).toContainText("量測中");
  await expect(page.getByRole("button", { name: /量測|註冊|撤銷/ })).toHaveCount(0);
  await expect(page.getByTestId("model-card-tiny:1b").getByTestId("model-command")).toHaveText(steps.MEASURE.next.command);
});
