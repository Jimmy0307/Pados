import { test, expect, type Page, type Request } from "@playwright/test";

// Mocked API: opening the passage behind a source, choosing documents of the knowledge base, and going on in a new
// conversation. The real model and database are covered by scripts/dogfood/chat_e2e.py.
const projectId = "325f8168-efec-4818-99ac-b00a03d6accd";
const evidenceId = "11111111-1111-4111-8111-111111111111";
const documentId = "22222222-2222-4222-8222-222222222222";
const model = { provider_id: "ollama-local", provider_kind: "ollama", provider_name: "Ollama", model: "qwen3:8b", model_ref: "ollama/qwen3:8b@sha256:aa",
  usable: true, code: null, reasons: [], measured: true, streaming: true, identity: "RUNTIME_REPORTED", context_window: 8192 };
const base = { conversation_id: "c1", state: "COMPLETE", reply_to: null, error_code: null, citations: [], context: {}, model: {}, usage: null, label: null };
const question = { ...base, id: "q1", seq: 1, role: "user", content: "How long does the seal last?", length: 28 };
const answer = { ...base, id: "a1", seq: 2, role: "assistant", content: "400 hours [S1].", length: 15, reply_to: "q1", label: "UNVERIFIED_MODEL_OUTPUT", model,
  citations: [{ reference: "S1", status: "GIVEN", source: "S1" }],
  context: { mode: "SEARCH", window: 8192, reserved_for_answer: 768, estimated_input_tokens: 60, history_dropped: 3, truncated: true, earlier_question_used: true, omitted: [],
    sources: [{ id: "S1", document: "manual.pdf", place: "p. 4", document_id: documentId, evidence_id: evidenceId, sha256: "a", first_line: 1, last_line: 1, tokens: 9, snippet: "The seal lasts 400 hours." }] } };
const carrier = { ...base, id: "s0", conversation_id: "c2", seq: 1, role: "user", content: "", length: 0, label: "UNVERIFIED_MODEL_OUTPUT",
  context: { kind: "CARRIED_SUMMARY", status: "DRAFT", method: "MODEL", from: "c1", from_title: "Seal", fallback: "Person: How long does the seal last?" } };
const draft = { ...base, id: "s1", conversation_id: "c2", seq: 2, role: "assistant", content: "They spoke about a seal.", length: 24, reply_to: "s0", label: "UNVERIFIED_MODEL_OUTPUT", model,
  context: { kind: "SUMMARY", window: 8192, history_dropped: 0 } };
const used = { ...carrier, content: "They spoke about a seal. It lasts 400 hours.", context: { ...carrier.context, status: "USED", edited: true, model: "qwen3:8b" } };

type Options = { draft?: object; full?: boolean; knowledge?: boolean };

async function openChat(page: Page, { draft: drafted = draft, full = false, knowledge = true }: Options = {}): Promise<Request[]> {
  const writes: Request[] = [];
  let done = false;
  const conversations = [{ id: "c1", project_id: projectId, title: "Seal" }];
  await page.route("**/api/**", (route) => route.fulfill({ json: {} }));
  await page.route("**/api/projects", (route) => route.fulfill({ json: { projects: [] } }));
  await page.route("**/api/mission-control", (route) => route.fulfill({ json: { projects: [], projection_only: true, authority: "PADOS",
    system_health: { alive: true, configured: true, usable: true, ready: true, degraded: false, blocked: false, state: "ready", checks: [] } } }));
  await page.route("**/control/**", (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (request.method() !== "GET") writes.push(request);
    if (path === "/control/projects") return route.fulfill({ json: { projects: [{ id: projectId, name: "Synthetic" }] } });
    if (path === "/control/chat/models") return route.fulfill({ json: { classification: "INTERNAL", models: [model] } });
    if (path === "/control/chat/conversations") return route.fulfill({ json: { conversations } });
    if (path === "/control/chat/conversations/c1") return route.fulfill({ json: { conversation: conversations[0], full, messages: [question, answer] } });
    if (path === "/control/chat/conversations/c1/continue") {
      conversations.unshift({ id: "c2", project_id: projectId, title: "Seal, continued" });
      return route.fulfill({ json: { conversation: conversations[0] } });
    }
    if (path === "/control/chat/conversations/c2/summary") done = true;
    if (path.startsWith("/control/chat/conversations/c2")) return route.fulfill({ json: { conversation: conversations[0], full: false, messages: [done ? used : carrier, drafted] } });
    if (path.endsWith(`/evidence/${evidenceId}`)) return route.fulfill({ json: { evidence: { id: evidenceId, document_id: documentId, title: "Manual", classification: "INTERNAL", version: 1, is_latest_version: true,
      file_name: "manual.pdf", content_hash: "a".repeat(64), unit: 1, section: "", anchor_label: "p. 4", start: 7, end: 32, quote: "The seal lasts 400 hours.", text: "Before The seal lasts 400 hours. After" } } });
    if (path.endsWith("/knowledge/documents")) return knowledge
      ? route.fulfill({ json: { documents: [{ id: documentId, title: "Manual", classification: "INTERNAL", status: "ACTIVE", latest_version: { file_name: "manual.pdf" } }], total: 1, limit: 100 } })
      : route.fulfill({ status: 503, json: { detail: "KNOWLEDGE_NOT_CONFIGURED", error: { code: "KNOWLEDGE_NOT_CONFIGURED", retryable: false, write_occurred: "NO" } } });
    if (path.endsWith("/documents")) return route.fulfill({ json: { documents: [{ path: "docs/plan.md" }] } });
    return route.fulfill({ json: {} });
  });
  await page.setViewportSize({ width: 390, height: 800 });
  await page.goto("/operator.html");
  await page.getByRole("button", { name: "Control Center" }).click();
  await page.locator(".nav-menu").click();
  await page.getByRole("navigation", { name: "控制中心導覽" }).getByRole("button", { name: "AI 對話", exact: true }).click();
  await page.locator("input[name=control-token]").fill("synthetic-control-value");
  await page.getByRole("button", { name: "使用 token" }).click();
  await page.getByRole("button", { name: "Seal", exact: true }).click();
  return writes;
}

const fits = async (page: Page) => expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);

test("a reference opens the passage it stands for", async ({ page }) => {
  const writes = await openChat(page);
  const citations = page.getByTestId("chat-citations");
  await citations.getByRole("button").click();
  await expect(citations.getByTestId("knowledge-evidence").locator("mark")).toHaveText("The seal lasts 400 hours.");
  await expect(page.getByTestId("chat-earlier")).toBeVisible();
  await fits(page);
  expect(writes).toEqual([]);
});

test("documents of the knowledge base can be chosen beside project files", async ({ page }) => {
  const writes = await openChat(page);
  await page.locator("select[name=chat-context]").selectOption("SELECTED");
  await expect(page.getByLabel("docs/plan.md")).toBeVisible();
  await page.getByTestId("chat-knowledge-documents").getByRole("checkbox").check();
  await page.locator("textarea[name=question]").fill("And the second one?");
  await page.getByRole("button", { name: "送出" }).click();
  await expect.poll(() => writes.length).toBe(1);
  expect(writes[0].postDataJSON()).toMatchObject({ mode: "SELECTED", documents: [], knowledge_documents: [documentId] });
  await fits(page);
});

test("without a knowledge base the project files can still be chosen", async ({ page }) => {
  await openChat(page, { knowledge: false });
  await page.locator("select[name=chat-context]").selectOption("SELECTED");
  await expect(page.getByTestId("chat-no-knowledge")).toBeVisible();
  await expect(page.getByLabel("docs/plan.md")).toBeVisible();
});

test("a summary is asked for, read, changed and only then used", async ({ page }) => {
  const writes = await openChat(page);
  await page.getByRole("button", { name: "用 qwen3:8b 產生摘要" }).click();
  const editor = page.getByTestId("chat-summary-draft");
  await expect(editor).toContainText("未經驗證的模型輸出");
  await expect(editor.locator("textarea")).toHaveValue("They spoke about a seal.");
  await page.locator("textarea[name=question]").fill("Go on?");
  await expect(page.getByRole("button", { name: "送出" })).toBeDisabled();
  await fits(page);
  await editor.locator("textarea").fill("They spoke about a seal. It lasts 400 hours.");
  await editor.getByRole("button", { name: "使用這段文字並繼續" }).click();
  await expect(page.getByTestId("chat-summary")).toContainText("已由人修改");
  await expect(page.getByTestId("chat-summary")).toContainText("未經驗證的模型輸出");
  await expect(page.getByRole("button", { name: "送出" })).toBeEnabled();
  expect(writes.map((item) => new URL(item.url()).pathname)).toEqual(["/control/chat/conversations/c1/continue", "/control/chat/conversations/c2/summary"]);
  expect(writes[0].postDataJSON().model).toEqual({ provider_id: model.provider_id, model_ref: model.model_ref });
  expect(writes[1].postDataJSON()).toEqual({ text: "They spoke about a seal. It lasts 400 hours.", method: "MODEL" });
  await fits(page);
});

test("a full conversation goes on, and a failed model leaves the last questions and answers", async ({ page }) => {
  await openChat(page, { full: true, draft: { ...draft, state: "FAILED", content: "", length: 0, error_code: "BACKEND_TIMEOUT" } });
  await expect(page.getByTestId("chat-continue")).toContainText("這個對話已滿");
  await page.locator("textarea[name=question]").fill("One more?");
  await expect(page.getByRole("button", { name: "送出" })).toBeDisabled();
  await page.getByRole("button", { name: "用 qwen3:8b 產生摘要" }).click();
  await expect(page.getByTestId("chat-reason")).toContainText("BACKEND_TIMEOUT");
  await expect(page.getByTestId("chat-summary-draft").locator("textarea")).toHaveValue("Person: How long does the seal last?");
  await expect(page.getByTestId("answer-s1").getByRole("button", { name: "再問一次" })).toBeEnabled();
});
