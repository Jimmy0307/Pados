import { test, expect, type Page, type Request, type Route } from "@playwright/test";

// Mocked API: AI Chat, Models, capacity and usage, and adding or removing a provider. The answers are fixtures; the
// real model, cancel and restart are covered by scripts/dogfood/chat_e2e.py.
const projectId = "325f8168-efec-4818-99ac-b00a03d6accd";
const measured = { provider_id: "ollama-local", provider_kind: "ollama", provider_name: "Ollama", model: "qwen3:8b", model_ref: "ollama/qwen3:8b@sha256:aa",
  usable: true, code: null, reasons: [], measured: true, streaming: true, identity: "RUNTIME_REPORTED", context_window: 8192 };
const refused = { ...measured, provider_id: "cpp", provider_name: "llama", model: "other.gguf", model_ref: "", usable: false, code: "MODEL_NOT_AUTHORIZED" };
const usage = { input_tokens: 40, input_basis: "MEASURED", output_tokens: 6, output_basis: "MEASURED", duration_ms: 900, duration_basis: "MEASURED", cost: null, currency: null, cost_basis: "UNKNOWN" };
const context = { mode: "SEARCH", sources: [{ id: "S1", document: "docs/plan.md", sha256: "a", first_line: 1, last_line: 3, tokens: 12, snippet: "The owner is Lin." }],
  omitted: [{ document: "docs/long.md", reason: "OVER_BUDGET" }], history_turns: 0, history_dropped: 0, window: 8192, reserved_for_answer: 768, estimated_input_tokens: 60, truncated: true };
const question = { id: "q1", conversation_id: "c1", seq: 1, role: "user", state: "COMPLETE", content: "Who owns the plan?", length: 18, reply_to: null, error_code: null, citations: [], context: {}, model: {}, usage: null, label: null };
const answer = { ...question, id: "a1", seq: 2, role: "assistant", state: "QUEUED", content: "", length: 0, reply_to: "q1", context, label: "UNVERIFIED_MODEL_OUTPUT",
  model: { provider_id: "ollama-local", provider_kind: "ollama", model: "qwen3:8b", model_ref: measured.model_ref, measured: true, streaming: true } };
const done = { ...answer, state: "COMPLETE", content: "Lin owns it [S1]. See also [S9].", length: 32, usage,
  citations: [{ reference: "S1", status: "GIVEN", source: "S1" }, { reference: "S9", status: "UNVERIFIED", source: null }] };
const event = (type: string, data: unknown) => `event: ${type}\ndata: ${JSON.stringify(data)}\n\n`;

type Backend = { writes: Request[]; asked: boolean; final: unknown; stream: (route: Route, count: number) => Promise<void> };

async function openCenter(page: Page, backend: Backend, extra: (page: Page) => Promise<void> = async () => undefined): Promise<void> {
  let streams = 0;
  await page.route("**/api/**", (route) => route.fulfill({ json: {} }));
  await page.route("**/api/projects", (route) => route.fulfill({ json: { projects: [] } }));
  await page.route("**/api/mission-control", (route) => route.fulfill({ json: { projects: [], projection_only: true, authority: "PADOS",
    system_health: { alive: true, configured: true, usable: true, ready: true, degraded: false, blocked: false, state: "ready", checks: [] } } }));
  await page.route("**/control/**", (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (request.method() !== "GET") backend.writes.push(request);
    if (path === "/control/projects") return route.fulfill({ json: { projects: [{ id: projectId, name: "Synthetic" }] } });
    if (path === "/control/chat/models") return route.fulfill({ json: { classification: "INTERNAL", models: [measured, refused] } });
    if (path === "/control/chat/conversations" && request.method() === "POST") return route.fulfill({ json: { conversation: { id: "c1", project_id: projectId, title: "Who owns the plan?" } } });
    if (path === "/control/chat/conversations") return route.fulfill({ json: { conversations: backend.asked ? [{ id: "c1", project_id: projectId, title: "Who owns the plan?" }] : [] } });
    if (path === "/control/chat/conversations/c1/messages") { backend.asked = true; return route.fulfill({ json: { message: answer } }); }
    if (path === "/control/chat/conversations/c1") return route.fulfill({ json: { conversation: { id: "c1", project_id: projectId }, messages: [question, backend.final ?? answer] } });
    if (path.endsWith("/stream")) return backend.stream(route, ++streams);
    if (path.endsWith("/cancel")) return route.fulfill({ json: { message: answer } });
    return route.fulfill({ json: {} });
  });
  await extra(page);
  await page.goto("/operator.html");
  await page.getByRole("button", { name: "Control Center" }).click();
}

const nav = (page: Page, name: string) => page.getByRole("navigation", { name: "控制中心導覽" }).getByRole("button", { name, exact: true });

async function useToken(page: Page): Promise<void> {
  await page.locator("input[name=control-token]").fill("synthetic-control-value");
  await page.getByRole("button", { name: "使用 token" }).click();
}

const sse = (route: Route, body: string) => route.fulfill({ status: 200, contentType: "text/event-stream", body });

async function ask(page: Page): Promise<void> {
  await nav(page, "AI 對話").click();
  await useToken(page);
  await page.locator("textarea[name=question]").fill("Who owns the plan?");
  await page.getByRole("button", { name: "送出" }).click();
}

test("an answer survives a lost connection and shows its sources, a false reference and its label", async ({ page }) => {
  const offsets: (string | null)[] = [];
  const backend: Backend = { writes: [], asked: false, final: null, stream: (route, count) => {
    offsets.push(new URL(route.request().url()).searchParams.get("offset"));
    return sse(route, count === 1 ? event("state", { state: "STREAMING" }) + event("text", { offset: 0, text: "Lin owns", next: 8 }) : event("done", { message: done }));
  } };
  await openCenter(page, backend);
  await ask(page);
  const shown = page.getByTestId("answer-a1");
  await expect(shown.getByTestId("answer-state")).toHaveText("已完成");
  expect(offsets).toEqual(["0", "8"]);
  await expect(shown.getByTestId("unverified-label")).toHaveText("未經驗證的模型輸出");
  await expect(shown).toContainText("Lin owns it [S1]");
  await expect(shown.getByTestId("chat-citations").locator("[data-status=UNVERIFIED]")).toContainText("S9");
  await expect(shown.getByTestId("chat-truncated")).toContainText("docs/long.md");
  await expect(shown.getByTestId("answer-usage")).toContainText("測量值");
  await page.getByText("無法在這裡使用的模型（1）").click();
  await expect(page.getByTestId("chat-unusable")).toContainText("MODEL_NOT_AUTHORIZED");
  await expect(page.locator("select[name=chat-model] option")).toHaveCount(1);
  // The answer changed nothing: the only writes are the conversation and the question.
  expect(backend.writes.map((item) => new URL(item.url()).pathname)).toEqual(["/control/chat/conversations", "/control/chat/conversations/c1/messages"]);
});

test("stop is sent to the server, and the partial text stays with its true state", async ({ page }) => {
  let release: () => void = () => undefined;
  const stopped = new Promise<void>((resolve) => { release = resolve; });
  const backend: Backend = { writes: [], asked: false, final: null, stream: async (route, count) => {
    if (count > 1) await stopped;
    return sse(route, count === 1 ? event("text", { offset: 0, text: "Lin", next: 3 }) : event("done", { message: { ...answer, state: "CANCELLED", content: "Lin", length: 3, usage } }));
  } };
  await openCenter(page, backend);
  await ask(page);
  await expect(page.getByTestId("answer-a1")).toContainText("Lin");
  await page.getByRole("button", { name: "停止", exact: true }).click();
  await expect.poll(() => backend.writes.some((item) => item.url().endsWith("/control/chat/messages/a1/cancel"))).toBe(true);
  release();
  await expect(page.getByTestId("answer-state")).toHaveText("已由您停止");
  await expect(page.getByTestId("chat-partial")).toBeVisible();
});

test("a refused first question keeps its text and says why", async ({ page }) => {
  await openCenter(page, quiet(), async (target) => {
    await target.route("**/control/chat/conversations/c1/messages", (route) => route.fulfill({ status: 422, json: { detail: "CHAT_KEY_LIKE_TEXT", error: { code: "CHAT_KEY_LIKE_TEXT", retryable: false } } }));
    await target.route("**/control/chat/conversations/c1", (route) => route.fulfill({ json: { conversation: { id: "c1", project_id: projectId }, messages: [] } }));
  });
  const loaded = page.waitForResponse((response) => response.url().endsWith("/control/chat/conversations/c1"));
  await ask(page);
  await loaded;
  await expect(page.getByTestId("chat-thread").getByRole("alert")).toBeVisible();
  await expect(page.locator("textarea[name=question]")).toHaveValue("Who owns the plan?");
});

test("asking again repeats the first settings until the person changes the form", async ({ page }) => {
  const backend: Backend = { writes: [], asked: true, final: done, stream: (route) => sse(route, "") };
  await openCenter(page, backend);
  await nav(page, "AI 對話").click();
  await useToken(page);
  await page.getByRole("button", { name: "Who owns the plan?" }).click();
  const again = page.getByTestId("answer-a1").getByRole("button", { name: "再問一次" });
  await again.click();
  await expect.poll(() => backend.writes.length).toBe(1);
  expect(backend.writes[0].postDataJSON().model ?? null).toBeNull();
  await page.locator("select[name=chat-context]").selectOption("OFF");
  await again.click();
  await expect.poll(() => backend.writes.length).toBe(2);
  expect(backend.writes[1].postDataJSON().model).toMatchObject({ mode: "OFF", documents: [], model_ref: measured.model_ref });
});

test("a work request opens as a draft and sends nothing by itself", async ({ page }) => {
  const backend: Backend = { writes: [], asked: true, final: done, stream: (route) => sse(route, "") };
  await openCenter(page, backend);
  await nav(page, "AI 對話").click();
  await useToken(page);
  await page.getByRole("button", { name: "Who owns the plan?" }).click();
  await page.getByRole("button", { name: "建立工作需求" }).click();
  await expect(page.locator("textarea[name=text]")).toHaveValue(/未經驗證的模型輸出，僅供參考/);
  expect(backend.writes).toEqual([]);
});

const row = { model: "qwen3:8b", digest: "sha256:" + "a".repeat(64), loaded: null, governance: "MEASURED_NOT_AUTHORIZED", profile_id: "mcp-1", reasons: [], authorized_by: [], authority: "", explanation: "",
  model_ref: measured.model_ref, provider_id: "ollama-local", provider_kind: "ollama", provider_name: "Ollama", identity: "RUNTIME_REPORTED", checked_at: null,
  next: { step: "AUTHORIZE", command: `pados model authorize ${measured.model_ref} --project <project id>`, code: null } };
const quiet = (): Backend => ({ writes: [], asked: false, final: null, stream: (route) => sse(route, "") });

test("models show the exact next step at the terminal, and only a started server has a stop button", async ({ page }) => {
  const backend = quiet();
  await openCenter(page, backend, async (target) => {
    await target.route("**/control/models", (route) => route.fulfill({ json: { models: [row], authorizations: { status: "OK", registrations: [] },
      runtimes: { cpp: { managed: true, state: "RUNNING", started_at: 1, model: "tiny.gguf" }, own: { managed: false, state: null, started_at: null, model: null } } } }));
    await target.route("**/control/workers", (route) => route.fulfill({ json: { workers: [], development_programs: [{ worker_type: "CODEX_CLI", display_name: "Codex", availability: "AUTH_REQUIRED", version: "1.2", reason: "", used_by: "DEVELOPMENT_FACTORY" }] } }));
  });
  await nav(page, "模型管理").click();
  await useToken(page);
  await expect(page.getByTestId("model-command")).toHaveText(row.next.command);
  await expect(page.getByRole("button", { name: /授權/ })).toHaveCount(0);
  await expect(page.getByTestId("coding-workers")).toContainText("需要登入");
  await expect(page.getByTestId("runtimes").getByRole("button")).toHaveCount(1);
  await page.getByTestId("runtimes").getByRole("button", { name: "停止" }).click();
  await expect.poll(() => backend.writes.map((item) => new URL(item.url()).pathname)).toEqual(["/control/providers/cpp/stop"]);
});

test("usage keeps unknown apart from zero and sends exactly the entered price", async ({ page }) => {
  const backend = quiet();
  const total = { calls: 2, succeeded: 1, input_tokens: 40, output_tokens: 6, duration_ms: 900, unknown_calls: 1, unpriced_calls: 2, tokens_basis: "UNKNOWN", costs: [] };
  await openCenter(page, backend, async (target) => {
    await target.route("**/control/model-usage?*", (route) => route.fulfill({ json: { days: 30, by_model: [{ ...total, provider_id: "ollama-local", model_name: "qwen3:8b" }], by_project: [{ ...total, project_id: projectId, name: "Synthetic" }], recent: [] } }));
    await target.route("**/control/model-capacity", (route) => route.fulfill({ json: { limits: { per_gpu: 1, queue_length: 8, wait_seconds: 120 }, exclusive_session: false,
      resources: { ram_total_mib: 32768, ram_available_mib: 10240, vram_total_mib: null, vram_free_mib: null, gpu_utilization_percent: null },
      tickets: [{ ticket_id: "t", provider_id: "ollama-local", model: "qwen3:8b", purpose: "CHAT", gpu: "gpu0", state: "WAITING", queued_at: 1, exclusive: false }] } }));
    await target.route("**/control/model-prices", (route) => { if (route.request().method() !== "GET") backend.writes.push(route.request()); return route.fulfill({ json: { prices: [] } }); });
  });
  await nav(page, "AI 容量與用量").click();
  await useToken(page);
  await expect(page.getByTestId("usage-by-model")).toContainText("未知");
  await expect(page.getByTestId("tickets")).toContainText("等待中");
  await expect(page.getByTestId("capacity")).toContainText("未知");
  for (const [name, value] of [["provider", "gw"], ["model", "m"], ["currency", "usd"], ["input", "0.5"]]) await page.locator(`input[name=price-${name}]`).fill(value);
  await page.getByRole("button", { name: "儲存價格" }).click();
  await expect(page.getByTestId("prices").getByRole("alert")).toBeVisible();
  expect(backend.writes).toHaveLength(0);
  await page.locator("input[name=price-output]").fill("2");
  await page.getByRole("button", { name: "儲存價格" }).click();
  await expect.poll(() => backend.writes[0]?.postDataJSON()).toEqual({ provider_id: "gw", model_name: "m", currency: "USD", input_per_million: "0.5", output_per_million: "2" });
});

test("a provider is added with the token, and removal says what still uses it", async ({ page }) => {
  const backend = quiet();
  const settings = { provider_id: "cpp", kind: "llama_cpp_native", display_name: "Own llama", enabled: true, endpoint: "http://127.0.0.1:8099", contract_path: null, timeout_seconds: 60, context_window: null,
    capability_requirement: null, project_ids: ["*"], max_classification: "INTERNAL", limits: { max_concurrent_calls: 1, max_output_tokens: 1024 }, auth_env: null, artifact_root: null, launch: null };
  const provider = { provider_id: "cpp", kind: "llama_cpp_native", display_name: "Own llama", source: "setup", enabled: true, settings, auth_env: null, auth_env_present: null,
    reachability: { state: "NOT_CHECKED", code: null, explanation: null }, models: [], checks: [], checked_at: null, circuit: null, recent_attempts: [] };
  await openCenter(page, backend, async (target) => {
    await target.route("**/control/providers", (route) => route.fulfill({ json: { setup_revision: 3, providers: [provider], governed_use: "", catalog: { status: "", profiles: [] }, authorizations: { status: "", registrations: [] } } }));
    await target.route("**/control/providers/cpp?*", (route) => { backend.writes.push(route.request()); return route.fulfill({ status: 409, json: {
      detail: { code: "PROVIDER_IN_USE", uses: [{ kind: "AUTHORIZED_MODEL", name: "llama/x", command: "pados model revoke llama/x" }] }, error: { code: "CONFLICT", retryable: false } } }); });
  });
  await nav(page, "AI 模型與連線 (Providers)").click();
  await useToken(page);
  await page.getByRole("button", { name: "新增連線" }).first().click();
  const add = page.getByTestId("provider-add");
  await add.locator("input[name=provider-id]").fill("my-server");
  await add.locator("select[name=provider-kind]").selectOption("openai_compatible");
  await add.locator("input[name=endpoint]").fill("http://127.0.0.1:9000");
  await add.locator("form button[type=submit]").click();
  await expect(add).toContainText("啟用之前它是關閉的");
  expect(new URL(backend.writes[0].url()).pathname).toBe("/control/providers/my-server");
  expect(backend.writes[0].postDataJSON()).toMatchObject({ kind: "openai_compatible", endpoint: "http://127.0.0.1:9000", expected_revision: 3 });
  await page.getByRole("button", { name: "編輯設定" }).click();
  await page.getByRole("button", { name: "移除連線" }).click();
  expect(backend.writes).toHaveLength(1);  // asked first
  await page.getByRole("button", { name: "確定移除" }).click();
  await expect(page.getByTestId("provider-remove")).toContainText("pados model revoke llama/x");
});

test("the chat works at 390 px and by keyboard", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 800 });
  const menu = page.locator(".nav-menu"); // on a narrow screen the pages are behind it
  const backend: Backend = { writes: [], asked: true, final: done, stream: (route) => sse(route, "") };
  await openCenter(page, backend);
  await menu.click();
  await nav(page, "AI 對話").click();
  await useToken(page);
  await page.getByRole("button", { name: "Who owns the plan?" }).focus();
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("answer-a1")).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await page.locator("textarea[name=question]").fill("Again?");
  await page.keyboard.press("Control+Enter");
  await expect.poll(() => backend.writes.length).toBe(1);
});

test("saved conversations can be read while the models cannot be listed; only asking is off", async ({ page }) => {
  const backend: Backend = { writes: [], asked: true, final: done, stream: (route) => sse(route, "") };
  let broken = true;
  await openCenter(page, backend, async (target) => {
    await target.route("**/control/chat/models?*", (route) => broken ? route.fulfill({ status: 503, json: { detail: "PROVIDERS_UNAVAILABLE" } }) : route.fallback());
  });
  await nav(page, "AI 對話").click();
  await useToken(page);
  await page.getByRole("button", { name: "Who owns the plan?" }).click();
  await expect(page.getByTestId("answer-a1")).toContainText("Lin owns it [S1]");
  await expect(page.locator("textarea[name=question]")).toHaveCount(0);
  await expect(page.getByTestId("chat-asking-off")).toBeVisible();
  await expect(page.getByTestId("answer-a1").getByRole("button", { name: "再問一次" })).toBeDisabled();
  broken = false;
  await page.getByRole("button", { name: "再試一次" }).click();
  await expect(page.locator("textarea[name=question]")).toBeVisible();
  await expect(page.getByTestId("answer-a1")).toBeVisible();
});

test("an answer that starts late does not take the person back from another conversation", async ({ page }) => {
  let release: () => void = () => undefined;
  const held = new Promise<void>((resolve) => { release = resolve; });
  const other = { ...question, id: "q2", conversation_id: "c2", content: "What is the budget?" };
  await openCenter(page, quiet(), async (target) => {
    await target.route("**/control/chat/conversations?*", (route) => route.fulfill({ json: { conversations: [{ id: "c2", project_id: projectId, title: "Budget" }] } }));
    await target.route("**/control/chat/conversations/c2", (route) => route.fulfill({ json: { conversation: { id: "c2", project_id: projectId }, messages: [other] } }));
    await target.route("**/control/chat/conversations/c1/messages", async (route) => { await held; await route.fulfill({ json: { message: answer } }); });
  });
  await ask(page);
  await page.getByRole("button", { name: "Budget" }).click();
  await expect(page.getByTestId("chat-thread")).toContainText("What is the budget?");
  const listed = page.waitForResponse((response) => response.url().includes("/control/chat/conversations?"));
  release();
  await listed;  // the list is read again, so the new conversation can be opened from there
  await page.waitForTimeout(200);
  await expect(page.getByRole("button", { name: "Budget" })).toHaveAttribute("aria-current", "true");
  await expect(page.getByTestId("chat-thread")).toContainText("What is the budget?");
});

test("the open conversation is in the address: reload and back bring it again", async ({ page }) => {
  await openCenter(page, { writes: [], asked: true, final: done, stream: (route) => sse(route, "") });
  await ask(page);
  await expect(page.getByTestId("answer-a1")).toBeVisible();
  await expect(page).toHaveURL(new RegExp(`#/chat\\?project=${projectId}&conversation=c1$`));
  await page.reload();
  await useToken(page);
  await expect(page.getByTestId("answer-a1")).toContainText("Lin owns it");
  await page.getByRole("button", { name: "新對話" }).click();
  await expect(page.getByTestId("answer-a1")).toHaveCount(0);
  await page.goBack();
  await expect(page.getByTestId("answer-a1")).toBeVisible();
});

test("the conversation of a refused first question is used for the next one", async ({ page }) => {
  const backend = quiet();
  let refuse = true;
  await openCenter(page, backend, async (target) => {
    await target.route("**/control/chat/conversations/c1/messages", (route) => {
      if (!refuse) return route.fallback();
      return route.fulfill({ status: 422, json: { detail: "CHAT_KEY_LIKE_TEXT", error: { code: "CHAT_KEY_LIKE_TEXT", retryable: false } } });
    });
    await target.route("**/control/chat/conversations/c1", (route) => backend.asked ? route.fallback() : route.fulfill({ json: { conversation: { id: "c1", project_id: projectId }, messages: [] } }));
  });
  await ask(page);
  await expect(page.getByTestId("chat-thread").getByRole("alert")).toBeVisible();
  refuse = false;
  await page.getByRole("button", { name: "新對話" }).click();
  await page.locator("textarea[name=question]").fill("Who owns the plan?");
  await page.getByRole("button", { name: "送出" }).click();
  await expect(page.getByTestId("answer-a1")).toBeVisible();
  const made = () => backend.writes.filter((item) => item.url().endsWith("/control/chat/conversations")).length;
  expect(made()).toBe(1);
  await page.getByRole("button", { name: "新對話" }).click();  // it is in use now: the next conversation is a new one
  await page.locator("textarea[name=question]").fill("Another?");
  await page.getByRole("button", { name: "送出" }).click();
  await expect.poll(made).toBe(2);
});
