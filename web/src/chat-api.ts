// SPDX-License-Identifier: AGPL-3.0-only
// AI Chat: the /control/chat calls and the reader of the answer stream. The stream is only a view of an answer that the
// server saves: closing it stops nothing, and it can be opened again at any offset.
import { controlRequest, LOCAL_ONLY } from "./control-actions";
import { authorizedInit, type ControlAuth } from "./control-auth";
import { HttpError, newRequestId, REQUEST_ID_HEADER } from "./http";
import { isLocalPage } from "./local-page";
import type { MadeBy, Sight } from "./pictures-api";
import type { Classification } from "./providers-api";

type Fetcher = typeof fetch | undefined;
const json = (method: string, body: unknown): RequestInit => ({ method, body: JSON.stringify(body) });
const id = (value: string) => encodeURIComponent(value);

export type Basis = "MEASURED" | "ESTIMATED" | "UNKNOWN";
export type AnswerState = "QUEUED" | "STREAMING" | "COMPLETE" | "TRUNCATED" | "CANCELLED" | "FAILED" | "INTERRUPTED";
export type ContextMode = "OFF" | "SEARCH" | "SELECTED";
export type ChatModel = {
  provider_id: string; provider_kind: string; provider_name: string; model: string; model_ref: string; usable: boolean;
  code: string | null; reasons: string[]; measured?: boolean; streaming?: boolean; identity?: string; context_window?: number;
  pictures?: Sight | null;
};
export type Conversation = { id: string; project_id: string; title: string; created_at: string; updated_at: string; questions?: number };
export type ChatSource = { id: string; document: string; sha256: string; first_line: number; last_line: number; tokens: number; snippet: string;
  place?: string; document_id?: string; evidence_id?: string };
export type ChatContext = {
  mode?: ContextMode; sources?: ChatSource[]; omitted?: { document: string; reason: string }[]; history_turns?: number;
  history_dropped?: number; window?: number; reserved_for_answer?: number; estimated_input_tokens?: number; truncated?: boolean;
  earlier_question_used?: boolean; summary_included?: boolean; history_shortened?: number;
  // The first row of a conversation that continues another one, and the answers that draft its summary.
  kind?: "CARRIED_SUMMARY" | "SUMMARY"; status?: "DRAFT" | "USED"; method?: SummaryMethod; edited?: boolean;
  model?: string | null; from?: string; from_title?: string; fallback?: string;
  pictures?: { id: string; name: string; width: number; height: number; tokens: number; made_by?: MadeBy | null }[];
};
export type SummaryMethod = "MODEL" | "LAST_TURNS";
export type Citation = { reference: string; status: "GIVEN" | "UNVERIFIED"; source: string | null };
export type ChatUsage = {
  input_tokens: number | null; input_basis: Basis; output_tokens: number | null; output_basis: Basis;
  duration_ms: number | null; duration_basis: Basis; cost: string | null; currency: string | null; cost_basis: Basis;
};
export type ChatMessage = {
  id: string; conversation_id: string; seq: number; role: "user" | "assistant"; state: AnswerState; content: string;
  length: number; reply_to: string | null; error_code: string | null; citations: Citation[]; context: ChatContext;
  model: { model?: string; provider_id?: string; model_ref?: string; streaming?: boolean; measured?: boolean; fallback_from?: { model: string; code: string }; escalation?: { offer_id: string; reasons: string[] } };
  usage: ChatUsage | null; label: string | null;
};
export type ModelChoice = { provider_id: string; model_ref: string; mode: ContextMode; documents: string[]; knowledge_documents: string[]; fallback: boolean };
export type ConversationView = { conversation: Conversation; full?: boolean; messages: ChatMessage[] };

export const chatModels = (auth: ControlAuth, projectId: string, f?: Fetcher) =>
  controlRequest<{ classification: Classification; models: ChatModel[] }>(`/control/chat/models?project_id=${id(projectId)}`, auth, {}, f);
export const listConversations = (auth: ControlAuth, projectId: string, f?: Fetcher) =>
  controlRequest<{ conversations: Conversation[] }>(`/control/chat/conversations?project_id=${id(projectId)}`, auth, {}, f);
export const createConversation = (auth: ControlAuth, projectId: string, title: string, f?: Fetcher) =>
  controlRequest<{ conversation: Conversation }>("/control/chat/conversations", auth, json("POST", { project_id: projectId, title }), f);
export const readConversation = (auth: ControlAuth, conversationId: string, f?: Fetcher) =>
  controlRequest<ConversationView>(`/control/chat/conversations/${id(conversationId)}`, auth, {}, f);
/** A new conversation that waits for its summary. ``model`` drafts it; null carries over the last questions and answers. */
export const continueConversation = (auth: ControlAuth, conversationId: string, title: string, model: Pick<ModelChoice, "provider_id" | "model_ref"> | null, key: string, f?: Fetcher) =>
  controlRequest<{ conversation: Conversation }>(`/control/chat/conversations/${id(conversationId)}/continue`, auth,
    json("POST", { idempotency_key: key, title, model }), f);
export const applySummary = (auth: ControlAuth, conversationId: string, text: string, method: SummaryMethod, f?: Fetcher) =>
  controlRequest<ConversationView>(`/control/chat/conversations/${id(conversationId)}/summary`, auth, json("POST", { text, method }), f);
export const deleteConversation = (auth: ControlAuth, conversationId: string, f?: Fetcher) =>
  controlRequest<{ deleted: string }>(`/control/chat/conversations/${id(conversationId)}`, auth, { method: "DELETE" }, f);
export const askQuestion = (auth: ControlAuth, conversationId: string, question: string, pictures: string[], choice: ModelChoice, key: string, f?: Fetcher) =>
  controlRequest<{ message: ChatMessage }>(`/control/chat/conversations/${id(conversationId)}/messages`, auth,
    json("POST", { question, pictures, idempotency_key: key, ...choice }), f);
export const cancelAnswer = (auth: ControlAuth, messageId: string, f?: Fetcher) =>
  controlRequest<{ message: ChatMessage }>(`/control/chat/messages/${id(messageId)}/cancel`, auth, { method: "POST" }, f);
export const askAgain = (auth: ControlAuth, messageId: string, choice: ModelChoice | null, key: string, f?: Fetcher) =>
  controlRequest<{ message: ChatMessage }>(`/control/chat/messages/${id(messageId)}/retry`, auth,
    json("POST", { idempotency_key: key, model: choice }), f);

export type StreamEvent =
  | { type: "state"; state: AnswerState }
  | { type: "text"; offset: number; text: string; next: number }
  | { type: "done"; message: ChatMessage }
  | { type: "reconnect"; next: number };

const EVENT_TYPES = new Set(["state", "text", "done", "reconnect"]);

/** One server-sent event block, or null for a comment (keep-alive) or an unknown event. */
export function parseEvent(block: string): StreamEvent | null {
  const lines = block.split("\n");
  const type = lines.find((line) => line.startsWith("event: "))?.slice(7);
  const data = lines.filter((line) => line.startsWith("data: ")).map((line) => line.slice(6)).join("\n");
  if (!type || !EVENT_TYPES.has(type) || !data) return null;
  return { type, ...(JSON.parse(data) as object) } as StreamEvent;
}

/** Read one stream until it ends or ``signal`` closes it. Offsets are the server's; the page never counts characters. */
export async function followAnswer(auth: ControlAuth, messageId: string, offset: number, signal: AbortSignal,
                                   onEvent: (event: StreamEvent) => void, fetcher: typeof fetch = (i, init) => fetch(i, init)): Promise<void> {
  if (!isLocalPage()) throw new Error(`${LOCAL_ONLY}: open the console on this computer (127.0.0.1)`);
  const init = authorizedInit(auth, { headers: { Accept: "text/event-stream", [REQUEST_ID_HEADER]: newRequestId() } });
  const response = await fetcher(`/control/chat/messages/${id(messageId)}/stream?offset=${offset}`, { ...init, signal });
  if (!response.ok || !response.body) {
    const body = (await response.json().catch(() => ({}))) as { error?: { code?: string }; detail?: unknown };
    const code = body.error?.code || (typeof body.detail === "string" ? body.detail : `HTTP_${response.status}`);
    throw new HttpError("SERVER_ERROR", response.status, code, response.headers.get(REQUEST_ID_HEADER) || "", false, "NO");
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return;
    buffer += decoder.decode(value, { stream: true });
    const blocks = buffer.split("\n\n");
    buffer = blocks.pop() ?? "";
    for (const block of blocks) {
      const event = parseEvent(block);
      if (event) onEvent(event);
    }
  }
}
