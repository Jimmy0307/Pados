import { test, expect, type Page, type Request } from "@playwright/test";

// Mocked API: exclusive mode, spending limits, the model suggestion, the cloud offer and the cloud provider form. The
// server's own decisions are covered by tests/runtime_plane and tests/integration/test_chat_cloud_postgres.py.
const projectId = "325f8168-efec-4818-99ac-b00a03d6accd";
const local = { provider_id: "ollama-local", provider_kind: "ollama", provider_name: "Ollama", model: "small:1b", model_ref: "ollama/small:1b@sha256:aa",
  usable: true, code: null, reasons: [], measured: true, streaming: true, context_window: 8192 };
const better = { ...local, model: "better:3b", model_ref: "ollama/better:3b@sha256:bb" };
const gateway = { ...local, provider_id: "acme", provider_kind: "enterprise_gateway", provider_name: "Acme", model: "big", model_ref: "enterprise_gateway/acme/big@sha256:cc", measured: false, streaming: false };
const resources = { ram_total_mib: 65536, ram_available_mib: 40960, vram_total_mib: 16384, vram_free_mib: 12288, vram_used_mib: 4096, gpu_utilization_percent: 3 };
const offer = { offer_id: "f".repeat(64), provider_id: "acme", provider_name: "Acme", model: "big", model_ref: gateway.model_ref, destination: "https://api.example.com",
  leaves: { earlier_turns: 0, summary: false, estimated_tokens: 120, documents: [], left_out: 0 }, classification: { project: "INTERNAL", highest_that_may_leave: "INTERNAL", permitted: true },
  cost: { basis: "ESTIMATED", currency: "USD", likely: "0.002", most: "0.004", used: "1.5", limit: "5", limit_currency: "USD", month: "2026-12", refusal: null } };

type Answers = Record<string, unknown>;

async function openCenter(page: Page, writes: Request[], answers: Answers): Promise<void> {
  await page.route("**/api/**", (route) => route.fulfill({ json: {} }));
  await page.route("**/api/projects", (route) => route.fulfill({ json: { projects: [] } }));
  await page.route("**/api/mission-control", (route) => route.fulfill({ json: { projects: [], projection_only: true, authority: "PADOS",
    system_health: { alive: true, configured: true, usable: true, ready: true, degraded: false, blocked: false, state: "ready", checks: [] } } }));
  await page.route("**/control/**", (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (request.method() !== "GET") writes.push(request);
    const key = `${request.method()} ${path}`;
    if (key in answers) return route.fulfill({ json: answers[key] as object });
    if (path === "/control/projects") return route.fulfill({ json: { projects: [{ id: projectId, name: "Synthetic" }] } });
    return route.fulfill({ json: {} });
  });
  await page.goto("/operator.html");
  await page.getByRole("button", { name: "Control Center" }).click();
}

async function visit(page: Page, name: string): Promise<void> {
  const menu = page.locator(".nav-menu"); // on a narrow screen the pages are behind it
  if (await menu.isVisible()) await menu.click();
  await page.getByRole("navigation", { name: "控制中心導覽" }).getByRole("button", { name, exact: true }).click();
  await page.locator("input[name=control-token]").fill("synthetic-control-value");
  await page.getByRole("button", { name: "使用 token" }).click();
}

const paths = (writes: Request[]) => writes.map((item) => `${item.method()} ${new URL(item.url()).pathname}`);
const noSideScroll = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);

test("a running model on the processor is said with its reason and with what to do", async ({ page }) => {
  await openCenter(page, [], {
    "GET /control/models": { models: [], runtimes: {}, authorizations: { status: "OK", registrations: [] } }, "GET /control/workers": { workers: [], development_programs: [] },
    "GET /control/exclusive-inference": { state: "RUNNING", commands: { plan: "pados exclusive plan", status: "pados exclusive status", restore: "pados exclusive restore" }, last_receipt: null,
      session: { started_at: "2026-12-26T01:00:00Z", model: "small.gguf", endpoint: "http://127.0.0.1:18080", context_tokens: 8192, paused: [],
        placement: { place: "PROCESSOR_ONLY", reason: "SERVER_HAS_NO_DEVICE", layers_on_card: null, layers: null, card_mib: 0, host_mib: 857 } } } });
  await visit(page, "模型管理");
  const place = page.getByTestId("exclusive").getByTestId("model-place");
  await expect(place).toContainText("只在處理器上執行");
  await expect(place).toContainText("CUDA");
  await expect(place).toContainText("857 MiB");
});

test("exclusive mode shows the check and the exact command, and has no start button", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const writes: Request[] = [];
  await openCenter(page, writes, {
    "GET /control/models": { models: [], runtimes: {}, authorizations: { status: "OK", registrations: [] } }, "GET /control/workers": { workers: [], development_programs: [
      { worker_type: "CODEX_CLI", display_name: "Codex", availability: "AVAILABLE", version: "1.0", reason: "", used_by: "DEVELOPMENT_FACTORY" }] },
    "GET /control/exclusive-inference": { state: "NEEDS_RESTORE", commands: { plan: "pados exclusive plan", status: "pados exclusive status", restore: "pados exclusive restore" },
      session: { started_at: "2026-12-24T01:00:00Z", model: "large.gguf", endpoint: "http://127.0.0.1:18080", context_tokens: 8192, paused: [{ name: "player.exe", outcome: "SUSPENDED" }] }, last_receipt: null },
    "GET /control/exclusive-inference/preflight": { config_file: "~/config.json", code: null,
      configuration: { model: "large.gguf", runtime: "llama-server.exe", context_tokens: 8192, allowlisted_programs: 2, unload_ollama: true, min_available_ram_mib: 6144, min_free_vram_mib: 0, ram_margin_mib: 4096, accept_paging: false },
      check: { plan_id: "0123456789abcdef", ready: true, refusals: [], resources, memory: { parts: 1, model_mib: 20480, gpu_share_mib: 11264, ram_needed_mib: 13312, ram_available_mib: 40960, fits: true }, devices: { names: null, part: null },
        will_pause: [{ name: "player.exe", rss_mib: 700 }], ai_runtimes: [], other_programs: { processes: 4, rss_mib: 2048 }, command: "pados exclusive run --approve 0123456789abcdef" } } });
  await visit(page, "模型管理");
  const panel = page.getByTestId("exclusive");
  await expect(panel.getByTestId("exclusive-state")).toHaveText("異常結束，尚未恢復");
  await expect(panel).toContainText("pados exclusive restore");
  await expect(panel.getByTestId("exclusive-why")).toContainText("無法啟動");
  await panel.getByRole("button", { name: "立即檢查這台電腦" }).click();
  await expect(panel.getByTestId("exclusive-fit")).toHaveText("模型放得下");
  await expect(panel.getByTestId("server-devices")).toContainText("pados exclusive plan");
  await expect(panel.getByTestId("exclusive-pause")).toContainText("player.exe");
  await expect(panel.getByTestId("exclusive-check")).toContainText("pados exclusive run --approve 0123456789abcdef");
  await expect(panel).toContainText("13.0 GiB");
  await expect(panel.getByRole("button", { name: /啟動/ })).toHaveCount(0);
  await expect(page.getByTestId("coding-workers")).toContainText("可由開發工廠執行");
  await expect(page.getByTestId("coding-workers").getByRole("link")).toHaveAttribute("href", "#/factory");
  expect(await noSideScroll(page)).toBe(true);
  expect(writes).toEqual([]);
});

test("a spending limit is shown with each part of its sum and saved as typed", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const writes: Request[] = [];
  const row = { provider_id: "acme", currency: "USD", measured: "1.25", estimated: "0", unknown: "0.25", held: "0", used: "1.5", limit: "5", left: "3.5" };
  const spending = { month: "2026-12", providers: [{ provider_id: "acme", name: "Acme" }], spending: [row] };
  await openCenter(page, writes, { "GET /control/spending-limits": spending, "PUT /control/spending-limits": { ...spending, spending: [{ ...row, limit: "9", left: "7.5" }] },
    "GET /control/model-capacity": { exclusive_session: false, resources, limits: { per_gpu: 1, queue_length: 8, wait_seconds: 120 }, tickets: [] }, "GET /control/model-usage": { days: 30, by_model: [], by_project: [], recent: [] }, "GET /control/model-prices": { prices: [] } });
  await visit(page, "AI 容量與用量");
  const shown = page.getByTestId("spending");
  await expect(shown).toContainText("未知 0.25");
  await shown.locator("select[name=limit-provider]").selectOption("acme");
  await shown.locator("input[name=limit-currency]").fill("usd");
  await shown.locator("input[name=limit-amount]").fill("9");
  await shown.getByRole("button", { name: "儲存上限" }).click();
  await expect(shown).toContainText("剩餘 USD 7.5");
  expect(paths(writes)).toEqual(["PUT /control/spending-limits"]);
  expect(writes[0].postDataJSON()).toEqual({ provider_id: "acme", currency: "USD", amount: "9" });
  expect(await noSideScroll(page)).toBe(true);
});

test("the suggestion explains itself and changes the model only when the person takes it", async ({ page }) => {
  const writes: Request[] = [];
  const row = { provider_id: "ollama-local", model: "better:3b", model_ref: better.model_ref, success_floor: 0.72, first_token_seconds: 0.4, loaded: false, fits_free_memory: true, context_room: 6000,
    reasons: ["FITS_FREE_GPU_MEMORY", "MEASURED_FOR_THIS"], resource_reasons: [] };
  await openCenter(page, writes, { "GET /control/chat/models": { classification: "INTERNAL", models: [gateway, local, better] }, "GET /control/chat/conversations": { conversations: [] },
    "GET /control/chat/model-suggestion": { task: "CODE", suggested: row, considered: [row], refused: [], resources, advice: { tier: "SMALL_MODEL", reason: "SMALL_MODEL_MEASURED_SUFFICIENT", thin_evidence: true } } });
  await visit(page, "AI 對話");
  const model = page.locator("select[name=chat-model]");
  await expect(model).toHaveValue(`ollama-local|${local.model_ref}`); // never the gateway by itself, although it is first
  const advice = page.getByTestId("model-advice");
  await advice.locator("summary").click();
  await advice.locator("select[name=advice-task]").selectOption("CODE");
  await advice.getByRole("button", { name: "取得建議" }).click();
  await expect(advice).toContainText("至少 72% 正確");
  await expect(model).toHaveValue(`ollama-local|${local.model_ref}`);
  await advice.getByRole("button", { name: "使用這個模型" }).click();
  await expect(model).toHaveValue(`ollama-local|${better.model_ref}`);
  expect(writes).toEqual([]);
});

test("a cloud offer sends nothing until the person agrees to exactly this one", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const writes: Request[] = [];
  const conversation = { id: "c1", project_id: projectId, title: "x" };
  await openCenter(page, writes, { "GET /control/chat/models": { classification: "INTERNAL", models: [gateway] }, "GET /control/chat/conversations": { conversations: [] },
    "POST /control/chat/conversations": { conversation }, "GET /control/chat/conversations/c1": { conversation, messages: [] },
    "POST /control/chat/conversations/c1/cloud-offer": { offers: [offer], reasons: ["NO_LOCAL_MODEL"], refusal: null, local: [], classification: "INTERNAL" },
    "POST /control/chat/conversations/c1/cloud-approval": { message: {} } });
  await visit(page, "AI 對話");
  await page.locator("textarea[name=question]").fill("Why?");
  await expect(page.getByRole("button", { name: "送出", exact: true })).toBeDisabled(); // no model was chosen
  await page.getByRole("button", { name: "本機無法回答？查看雲端選項" }).click();
  const shown = page.getByTestId("cloud-offer-acme");
  await expect(shown).toContainText("https://api.example.com");
  await expect(shown).toContainText("USD 0.002，最多 0.004");
  const send = shown.getByRole("button", { name: "送出這一個問題" });
  await expect(send).toBeDisabled();
  expect(await noSideScroll(page)).toBe(true);
  expect(paths(writes)).toEqual(["POST /control/chat/conversations", "POST /control/chat/conversations/c1/cloud-offer"]);
  const [label, box] = [await shown.locator(".chat-check").boundingBox(), await shown.getByRole("checkbox").boundingBox()];
  expect(box!.width).toBeLessThan(30);  // beside its text, not in a wide field of its own
  expect(box!.x - label!.x).toBeLessThan(30);
  await shown.getByRole("checkbox").check();
  await send.click();
  await expect.poll(() => writes.length).toBe(3);
  expect(writes[2].postDataJSON()).toMatchObject({ question: "Why?", offer_id: offer.offer_id, message_id: null });
  await expect(page.getByTestId("cloud-panel")).toHaveCount(0);
  await expect(page.locator("textarea[name=question]")).toHaveValue("");  // it was sent, so nothing is unsaved
});

test("what was typed after a cloud offer was opened stays when the question is sent", async ({ page }) => {
  const conversation = { id: "c1", project_id: projectId, title: "x" };
  await openCenter(page, [], { "GET /control/chat/models": { classification: "INTERNAL", models: [gateway] }, "GET /control/chat/conversations": { conversations: [] },
    "POST /control/chat/conversations": { conversation }, "GET /control/chat/conversations/c1": { conversation, messages: [] },
    "POST /control/chat/conversations/c1/cloud-offer": { offers: [offer], reasons: ["NO_LOCAL_MODEL"], refusal: null, local: [], classification: "INTERNAL" },
    "POST /control/chat/conversations/c1/cloud-approval": { message: {} } });
  await visit(page, "AI 對話");
  const question = page.locator("textarea[name=question]");
  await question.fill("Why?");
  await page.getByRole("button", { name: "本機無法回答？查看雲端選項" }).click();
  const shown = page.getByTestId("cloud-offer-acme");
  await question.fill("Another question");
  await shown.getByRole("checkbox").check();
  await shown.getByRole("button", { name: "送出這一個問題" }).click();
  await expect(page.getByTestId("cloud-panel")).toHaveCount(0);
  await expect(question).toHaveValue("Another question");
});

test("a picture that was added after a cloud offer was opened stays when the question is sent", async ({ page }) => {
  const conversation = { id: "c1", project_id: projectId, title: "x" };
  const picture = (id: string) => ({ id, name: `${id}.png`, media_type: "image/png", width: 8, height: 8, size_bytes: 90, sha256: id, origin: "UPLOAD", created_at: "2026-12-28T00:00:00Z" });
  await openCenter(page, [], { "GET /control/chat/models": { classification: "INTERNAL", models: [gateway] }, "GET /control/chat/conversations": { conversations: [] },
    "POST /control/chat/conversations": { conversation }, "GET /control/chat/conversations/c1": { conversation, messages: [] },
    "GET /control/chat/conversations/c1/pictures": { pictures: [picture("early"), picture("late")] },
    "POST /control/chat/conversations/c1/cloud-offer": { offers: [offer], reasons: ["NO_LOCAL_MODEL"], refusal: null, local: [], classification: "INTERNAL" },
    "POST /control/chat/conversations/c1/cloud-approval": { message: {} } });
  await visit(page, "AI 對話");
  const look = page.getByRole("button", { name: "本機無法回答？查看雲端選項" });
  await page.locator("textarea[name=question]").fill("Why?");
  await look.click();
  const boxes = page.getByTestId("chat-pictures").getByRole("checkbox");
  await boxes.nth(0).check();
  await look.click();  // this offer has the first picture
  const shown = page.getByTestId("cloud-offer-acme");
  await expect(shown).toBeVisible();
  await boxes.nth(1).check();
  await shown.getByRole("checkbox").check();
  await shown.getByRole("button", { name: "送出這一個問題" }).click();
  await expect(page.getByTestId("cloud-panel")).toHaveCount(0);
  await expect(boxes.nth(1)).toBeChecked();
  await expect(boxes.nth(0)).not.toBeChecked();
});

test("a cloud API is added from its address and the name of its key", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const writes: Request[] = [];
  await openCenter(page, writes, { "GET /control/providers": { setup_revision: 4, providers: [], governed_use: "", catalog: { status: "OK", profiles: [] }, authorizations: { status: "OK", registrations: [] } },
    "POST /control/provider-templates/openai-compatible": { provider: {}, setup_revision: 5 } });
  await visit(page, "AI 模型與連線 (Providers)");
  const form = page.getByTestId("cloud-api");
  await form.getByRole("button", { name: "新增雲端 API" }).click();
  for (const [name, value] of [["id", "acme"], ["url", "https://api.example.com/v1"], ["env", "sk-typed-by-mistake"], ["context", "32000"]]) await form.locator(`input[name=cloud-${name}]`).fill(value);
  await form.getByRole("button", { name: "建立（停用狀態）" }).click();
  await expect(form.getByRole("alert")).toContainText("環境變數");
  expect(writes).toEqual([]);
  await form.locator("input[name=cloud-env]").fill("ACME_API_KEY");
  await form.getByRole("button", { name: "建立（停用狀態）" }).click();
  await expect(form).toContainText("已新增 acme");
  expect(writes[0].postDataJSON()).toMatchObject({ provider_id: "acme", auth_env: "ACME_API_KEY", max_classification: "PUBLIC", expected_revision: 4 });
  expect(await noSideScroll(page)).toBe(true);
});
