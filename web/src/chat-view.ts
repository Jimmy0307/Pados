// SPDX-License-Identifier: AGPL-3.0-only
// Pure logic of AI Chat: how stream events change a message, plain words for codes, and the work-request draft.
import type { AnswerState, ChatMessage, ChatUsage, StreamEvent, SummaryMethod } from "./chat-api";
import { hasMessage, type MessageKey, type Translate } from "./i18n";
import { codeKey } from "./providers-view";

const ACTIVE = new Set<AnswerState>(["QUEUED", "STREAMING"]);
const PARTIAL = new Set<AnswerState>(["TRUNCATED", "CANCELLED", "FAILED", "INTERRUPTED"]);
const TITLE_LENGTH = 60;
const DRAFT_LENGTH = 1600;  // the work request form accepts no more

export const isActive = (state: AnswerState): boolean => ACTIVE.has(state);
/** Text that arrived but is not a finished answer. */
export const isPartial = (message: ChatMessage): boolean => PARTIAL.has(message.state) && message.content.length > 0;

export function stateTone(state: AnswerState): "ok" | "warning" | "error" | "unknown" {
  if (state === "COMPLETE") return "ok";
  if (state === "FAILED" || state === "INTERRUPTED") return "error";
  return isActive(state) ? "unknown" : "warning";
}

/** The message after one event. Offsets count characters the way the server does (code points, not UTF-16 units), so a
 * piece that overlaps the text the page already has adds only what is new. */
export function applyEvent(message: ChatMessage, event: StreamEvent): ChatMessage {
  if (event.type === "done") return event.message;
  if (event.type === "state") return { ...message, state: event.state };
  if (event.type === "text" && event.offset <= message.length && event.next > message.length) {
    const fresh = Array.from(event.text).slice(message.length - event.offset).join("");
    return { ...message, content: message.content + fresh, length: event.next };
  }
  return message;
}

/** Freshly read messages, without going back behind text that the stream already delivered. */
export function mergeSaved(shown: ChatMessage[], saved: ChatMessage[]): ChatMessage[] {
  return saved.map((item) => {
    const now = shown.find((other) => other.id === item.id);
    return now && isActive(item.state) && now.length > item.length ? now : item;
  });
}

/** A closed code in plain words: its own message, a provider message, or a general one. */
export function reasonKey(code: string): MessageKey {
  const head = code.split(":")[0].trim();
  const own = `error.${head}`;
  if (hasMessage(own)) return own;
  if (head.startsWith("ENDPOINT_FAILURE") || head.startsWith("BACKEND_HTTP_")) return "error.RUNTIME_FAILED";
  return codeKey(head) ?? "error.generic";
}

/** A conversation is named after its first question. */
export function titleFrom(question: string): string {
  const line = question.trim().replace(/\s+/g, " ");
  const chars = Array.from(line);
  return chars.length > TITLE_LENGTH ? `${chars.slice(0, TITLE_LENGTH).join("")}…` : line;
}

export function workDraft(question: string, answer: string, t: Translate): { title: string; text: string } {
  return { title: t("chat.workRequest.title", { question: titleFrom(question) }),
    text: t("chat.workRequest.body", { question, answer }).slice(0, DRAFT_LENGTH) };
}

/** A cost as stored, without the zeros at its end. */
export function amount(cost: string): string {
  const written = withoutExponent(cost);
  return written.includes(".") ? written.replace(/\.?0+$/, "") : written;
}

/** "0E-10" or "1.5E-7", as the database writes a very small number, with its digits only. */
function withoutExponent(cost: string): string {
  const found = /^(\d+)(?:\.(\d+))?E([+-]?\d{1,3})$/i.exec(cost);
  if (!found) return cost;
  const [whole, part, exponent] = [found[1], found[2] ?? "", Number(found[3])];
  const digits = (whole + part).padEnd(whole.length + exponent, "0");
  const point = whole.length + exponent;
  const text = point > 0 ? `${digits.slice(0, point)}.${digits.slice(point)}` : `0.${"0".repeat(-point)}${digits}`;
  return text.replace(/^0+(?=\d)/, "").replace(/\.$/, "");
}

export function usageText(usage: ChatUsage | null, t: Translate): string {
  if (!usage) return t("chat.usage.none");
  const shown = (value: number | null) => value === null ? "—" : String(value);
  return t("chat.usage", {
    input: shown(usage.input_tokens), inputBasis: t(`basis.${usage.input_basis}`),
    output: shown(usage.output_tokens), outputBasis: t(`basis.${usage.output_basis}`),
    seconds: usage.duration_ms === null ? "—" : (usage.duration_ms / 1000).toFixed(1) });
}

const TITLE_MAX = 200; // as the server

/** The title of a conversation that goes on with another one, marked once however often it is continued. */
export function continuedTitle(title: string, t: Translate): string {
  const mark = t("chat.continue.title", { title: "" }).trim();
  if (title.endsWith(mark)) return title;
  return t("chat.continue.title", { title: Array.from(title).slice(0, TITLE_MAX - mark.length - 2).join("") });
}

export const isCarrier = (message: ChatMessage): boolean => message.context.kind === "CARRIED_SUMMARY";
export const isSummaryDraft = (message: ChatMessage): boolean => message.context.kind === "SUMMARY";

/** Whether earlier questions no longer reach the model. Only the newest answer counts: a larger model may fit them. */
export function dropsHistory(messages: ChatMessage[]): boolean {
  const answers = messages.filter((item) => item.role === "assistant" && !isSummaryDraft(item) && item.context.window !== undefined);
  return (answers[answers.length - 1]?.context.history_dropped ?? 0) > 0;
}

/** What a person can start from: the newest text a model wrote, or the last questions and answers. */
export function summaryChoices(carrier: ChatMessage, drafts: ChatMessage[]): { model: string; lastTurns: string; start: SummaryMethod } {
  const written = drafts.filter((item) => !isActive(item.state) && item.content.trim());
  const model = written[written.length - 1]?.content.trim() ?? "";
  return { model, lastTurns: carrier.context.fallback ?? "", start: model ? "MODEL" : "LAST_TURNS" };
}
