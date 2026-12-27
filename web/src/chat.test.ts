// SPDX-License-Identifier: AGPL-3.0-only
// AI Chat: the stream reader, reconnecting without losing or repeating text, and an answer that always says what it is.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { askQuestion, deleteConversation, followAnswer, parseEvent, type ChatMessage, type StreamEvent } from "./chat-api";
import { Answer } from "./chat-answer";
import { SummaryDraft } from "./chat-continue";
import { followToEnd, MAX_RECONNECTS, type Link } from "./chat-stream";
import { amount, applyEvent, continuedTitle, dropsHistory, isPartial, mergeSaved, reasonKey, summaryChoices, titleFrom, usageText, workDraft } from "./chat-view";
import { CONTROL_TOKEN_HEADER, CSRF_HEADER, type SessionAuth } from "./control-auth";
import { LocaleContext, translator } from "./i18n";

const session: SessionAuth = { kind: "session", csrfToken: "csrf-9", deviceId: "dev_9" };
const t = translator("en");

function message(overrides: Partial<ChatMessage> = {}): ChatMessage {
  return { id: "m1", conversation_id: "c1", seq: 2, role: "assistant", state: "STREAMING", content: "Hi", length: 2, reply_to: "m0",
    error_code: null, citations: [], context: {}, model: { model: "qwen3:8b", streaming: true }, usage: null, label: "UNVERIFIED_MODEL_OUTPUT", ...overrides };
}

function streamOf(...parts: Uint8Array[]): Response {
  return new Response(new ReadableStream({ start(controller) { parts.forEach((part) => controller.enqueue(part)); controller.close(); } }), { status: 200 });
}

beforeEach(() => { vi.stubGlobal("location", { hostname: "127.0.0.1" }); });
afterEach(() => { vi.unstubAllGlobals(); });

describe("the answer stream", () => {
  it("reads events that arrive in any pieces, also inside one character", async () => {
    const bytes = new TextEncoder().encode(': waiting\n\nevent: state\ndata: {"state":"STREAMING"}\n\nevent: text\ndata: {"offset":0,"text":"你好","next":2}\n\n');
    const events: StreamEvent[] = [];
    const fetcher = vi.fn(async () => streamOf(bytes.slice(0, 85), bytes.slice(85, 90), bytes.slice(90)));
    await followAnswer(session, "m1", 0, new AbortController().signal, (event) => events.push(event), fetcher as unknown as typeof fetch);
    expect(events).toEqual([{ type: "state", state: "STREAMING" }, { type: "text", offset: 0, text: "你好", next: 2 }]);
    const [url, init] = fetcher.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/control/chat/messages/m1/stream?offset=0");
    expect(new Headers(init.headers).get(CSRF_HEADER)).toBeNull();  // a read
  });

  it("never sends the token from a page on another host", async () => {
    vi.stubGlobal("location", { hostname: "pados.example.com" });
    const fetcher = vi.fn();
    await expect(followAnswer("value", "m1", 0, new AbortController().signal, () => undefined, fetcher)).rejects.toThrow("CONTROL_TOKEN_LOCAL_ONLY");
    expect(fetcher).not.toHaveBeenCalled();
  });

  it("ignores keep-alives and unknown events", () => {
    expect(parseEvent(": waiting")).toBeNull();
    expect(parseEvent('event: tool_call\ndata: {"name":"x"}')).toBeNull();
  });

  it("reconnects where the text ended and stops at done", async () => {
    let length = 0;
    const offsets: number[] = [];
    const links: Link[] = [];
    const follow: typeof followAnswer = async (_auth, _id, offset, _signal, onEvent) => {
      offsets.push(offset);
      if (offsets.length === 1) { onEvent({ type: "text", offset: 0, text: "abc", next: 3 }); throw new Error("cut"); }
      if (offsets.length === 2) return;  // the server closed a long stream
      onEvent({ type: "done", message: message({ state: "COMPLETE" }) });
    };
    await followToEnd(session, "m1", () => length, new AbortController().signal, (event) => { if (event.type === "text") length = event.next; }, (link) => links.push(link), follow, 0);
    expect(offsets).toEqual([0, 3, 3]);
    expect(links).toEqual(["OK", "RECONNECTING", "RECONNECTING", "OK"]);
  });

  it("says LOST after repeated failures instead of trying for ever", async () => {
    const follow = vi.fn(async () => { throw new Error("down"); });
    const links: Link[] = [];
    await followToEnd(session, "m1", () => 0, new AbortController().signal, () => undefined, (link) => links.push(link), follow, 0);
    expect(follow).toHaveBeenCalledTimes(MAX_RECONNECTS + 1);
    expect(links.at(-1)).toBe("LOST");
  });
});

describe("a message", () => {
  it("adds only new text, counted in characters like the server", () => {
    const start = message({ content: "a😀", length: 2 });
    expect(applyEvent(start, { type: "text", offset: 0, text: "a😀b", next: 3 })).toMatchObject({ content: "a😀b", length: 3 });
    expect(applyEvent(start, { type: "text", offset: 0, text: "a", next: 1 })).toBe(start);
    expect(applyEvent(start, { type: "text", offset: 5, text: "z", next: 6 })).toBe(start);
    expect(applyEvent(start, { type: "done", message: message({ state: "CANCELLED" }) }).state).toBe("CANCELLED");
  });

  it("does not go back when an older saved copy is read, and takes the final one", () => {
    const shown = [message({ content: "abcdef", length: 6 })];
    expect(mergeSaved(shown, [message({ content: "abc", length: 3 })])[0].content).toBe("abcdef");
    expect(mergeSaved(shown, [message({ content: "abc", length: 3, state: "INTERRUPTED" })])[0]).toMatchObject({ content: "abc", state: "INTERRUPTED" });
  });

  it("explains codes, names a conversation and prepares a draft within the form's limit", () => {
    expect(reasonKey("ENDPOINT_FAILURE:ConnectError")).toBe("error.RUNTIME_FAILED");
    expect(reasonKey("RUNTIME_VERSION_NOT_MEASURED")).toBe("providers.code.RUNTIME_VERSION_NOT_MEASURED");
    expect(Array.from(titleFrom("字".repeat(80)))).toHaveLength(61);
    expect([amount("0.0016100000"), amount("12.000"), amount("0.0"), amount("100")]).toEqual(["0.00161", "12", "0", "100"]);
    expect([amount("0E-10"), amount("0E+2"), amount("1.50E-7"), amount("3E-8"), amount("1.2E+3")]).toEqual(["0", "0", "0.00000015", "0.00000003", "1200"]);
    const draft = workDraft("Fix the link", "x".repeat(5000), t);
    expect(draft.text).toHaveLength(1600);
    expect(draft.text).toContain("Unverified model output");
    expect(usageText({ input_tokens: 5, input_basis: "MEASURED", output_tokens: null, output_basis: "UNKNOWN", duration_ms: 1500,
      duration_basis: "MEASURED", cost: null, currency: null, cost_basis: "UNKNOWN" }, t)).toBe("5 tokens in (measured) · — out (unknown) · 1.5 s");
  });

  it("shows its state, the unverified label, a false reference and text from a model as text", () => {
    const shown = message({ state: "CANCELLED", content: '<img src=x onerror="alert(1)"> [S1] [S9]', error_code: "BACKEND_TIMEOUT",
      citations: [{ reference: "S1", status: "GIVEN", source: "S1" }, { reference: "S9", status: "UNVERIFIED", source: null }],
      context: { sources: [{ id: "S1", document: "docs/a.md", sha256: "x", first_line: 1, last_line: 4, tokens: 9, snippet: "alpha" }], omitted: [{ document: "b.md", reason: "KEY_LIKE_TEXT" }], truncated: true } });
    expect(isPartial(shown)).toBe(true);
    const nothing = () => undefined;
    const html = renderToStaticMarkup(createElement(LocaleContext.Provider, { value: "en" }, createElement(Answer, { message: shown, link: "OK", busy: false, stopping: false,
      canAskAgain: true, onStop: nothing, onAgain: nothing, onReload: nothing, onWorkRequest: nothing })));
    expect(html).toContain("Unverified model output");
    expect(html).toContain("Stopped by you");
    expect(html).toContain("This answer is incomplete");
    expect(html).toContain('data-status="UNVERIFIED"');
    expect(html).toContain("docs/a.md, lines 1–4");
    expect(html).toContain("not sent: it contains something that looks like a key");
    expect(html).not.toContain("<img");
  });
});

it("asks with the session's CSRF header and deletes with the token", async () => {
  const fetcher = vi.fn(async () => new Response("{}", { status: 200 }));
  await askQuestion(session, "c1", "Why?", ["i1"], { provider_id: "p", model_ref: "r", mode: "OFF", documents: [], knowledge_documents: [], fallback: false }, "key-12345", fetcher as typeof fetch);
  await deleteConversation("value", "c1", fetcher as typeof fetch);
  const calls = fetcher.mock.calls as unknown as [string, RequestInit][];
  expect(JSON.parse(String(calls[0][1].body))).toEqual({ question: "Why?", pictures: ["i1"], idempotency_key: "key-12345", provider_id: "p", model_ref: "r", mode: "OFF", documents: [], knowledge_documents: [], fallback: false });
  expect(new Headers(calls[0][1].headers).get(CSRF_HEADER)).toBe("csrf-9");
  expect(calls[1][1].method).toBe("DELETE");
  expect(new Headers(calls[1][1].headers).get(CONTROL_TOKEN_HEADER)).toBe("value");
});

describe("going on in a new conversation", () => {
  const carrier = message({ id: "s0", role: "user", state: "COMPLETE", content: "", context: { kind: "CARRIED_SUMMARY", status: "DRAFT", fallback: "Person: Why?" } });
  const draft = (state: ChatMessage["state"], content: string) => message({ state, content, context: { kind: "SUMMARY" } });

  it("is offered by the newest answer only, and never by a draft", () => {
    const answered = (dropped: number) => message({ state: "COMPLETE", context: { window: 8192, history_dropped: dropped } });
    expect(dropsHistory([answered(0), answered(2)])).toBe(true);
    expect(dropsHistory([answered(2), answered(0)])).toBe(false);
    expect(dropsHistory([message({ context: { kind: "SUMMARY", window: 8192, history_dropped: 3 } })])).toBe(false);
  });

  it("starts from the model's text, or from the last turns when the model wrote nothing", () => {
    expect(summaryChoices(carrier, [draft("COMPLETE", " One. "), draft("FAILED", "")])).toEqual({ model: "One.", lastTurns: "Person: Why?", start: "MODEL" });
    expect(summaryChoices(carrier, [draft("FAILED", "")]).start).toBe("LAST_TURNS");
    expect(summaryChoices(carrier, [draft("STREAMING", "On")]).model).toBe("");
  });

  it("shows the draft as unverified and editable", () => {
    const html = renderToStaticMarkup(createElement(LocaleContext.Provider, { value: "en" },
      createElement(SummaryDraft, { carrier, drafts: [draft("COMPLETE", "Pumps leak.")], writing: false, busy: false, onUse: () => undefined })));
    expect(html).toContain("Pumps leak.</textarea>");
    expect(html).toContain("Unverified model output");
  });

  it("marks a title once and keeps it within the server's limit", () => {
    expect(continuedTitle("Pump", t)).toBe("Pump (continued)");
    expect(continuedTitle("Pump (continued)", t)).toBe("Pump (continued)");
    expect(Array.from(continuedTitle("x".repeat(200), t)).length).toBeLessThanOrEqual(200);
  });
});
