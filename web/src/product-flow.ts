// SPDX-License-Identifier: AGPL-3.0-only
// Pure logic of the product work loop page: reading the captured
// TaskEnvelope's root goal, the probe's evidence, the run phase, the candidate's decision state and plain-language
// failures. Nothing here decides anything: it shapes what the existing control routes accept and return. A result is
// shown as accepted only when the backend recorded an APPROVE decision for it (Model Output ≠ Truth; Execution Complete
// ≠ Semantic Acceptance).
import { HttpError } from "./http";
import { hasMessage, type MessageKey } from "./i18n";

export const SUMMARY_CAPABILITY = "SUMMARIZE";

/** The root goal id of the TaskEnvelope the server captured in the work request body (null when there is none). */
export function rootGoalId(body: unknown): string | null {
  if (typeof body !== "string") return null;
  try {
    const parsed = JSON.parse(body) as { task_envelope?: { normalized_goals?: Array<{ goal_id?: unknown }> } };
    const goal = parsed.task_envelope?.normalized_goals?.[0]?.goal_id;
    return typeof goal === "string" && goal ? goal : null;
  } catch {
    return null;
  }
}

export type ProbeReport = { filesChecked: number | null; referencesChecked: number | null; broken: Array<{ file: string; target: string }>; error: string | null; where?: string };

/** The link check's report (its stderr artifact): counts and broken links; an unreadable report is an error. */
export function parseProbeReport(text: string | null | undefined): ProbeReport | null {
  if (!text) return null;
  try {
    const value = JSON.parse(text) as Record<string, unknown>;
    const broken = Array.isArray(value.broken) ? value.broken.filter((item): item is { file: string; target: string } =>
      typeof item === "object" && item !== null && typeof (item as { file?: unknown }).file === "string"
      && typeof (item as { target?: unknown }).target === "string").map(({ file, target }) => ({ file, target })) : [];
    return {
      filesChecked: typeof value.files_checked === "number" ? value.files_checked : null,
      referencesChecked: typeof value.references_checked === "number" ? value.references_checked : null,
      broken,
      error: typeof value.error === "string" ? value.error : null,
      ...(typeof value.where === "string" && value.where ? { where: value.where.slice(0, 200) } : {}),
    };
  } catch {
    return { filesChecked: null, referencesChecked: null, broken: [], error: "REPORT_UNREADABLE" };
  }
}

/** The model's draft from a job's stdout artifact; null for anything else (the link check has no such field). */
export function parseDraft(text: string | null | undefined): string | null {
  try {
    const value = JSON.parse(text || "null") as { result_summary?: unknown } | null;
    if (typeof value?.result_summary !== "string") return null;
    const draft = value.result_summary.trim();
    if (!draft.startsWith("{")) return draft || null;
    // A model bound to a JSON answer returns the same field once more inside the text.
    const inner = JSON.parse(draft) as { result_summary?: unknown };
    return typeof inner.result_summary === "string" ? inner.result_summary.trim() || null : draft;
  } catch {
    return null;
  }
}

/** Whether a stored output is a model's answer. It also holds for a cut-off text, which no longer parses as JSON. */
export function isModelAnswer(text: string | null | undefined): boolean {
  return /^\s*\{\s*"result_summary"\s*:/.test(text || "");
}

export type LoopPhase = "not_started" | "running" | "paused" | "completed" | "waiting_human" | "blocked" | "failed" | "cancelled";

export function loopPhase(status: string | null | undefined): LoopPhase {
  switch ((status || "").toUpperCase()) {
    case "": case "DRAFT": case "PENDING_APPROVAL": case "READY": return "not_started";
    case "RUNNING": case "VALIDATING": return "running";
    case "PAUSED": return "paused";
    case "COMPLETED": return "completed";
    case "WAITING_HUMAN": return "waiting_human";
    case "BLOCKED": return "blocked";
    case "CANCELLED": return "cancelled";
    default: return "failed";  // FAILED_*, TIMED_OUT, PARTIALLY_COMPLETED: not a result that can be submitted
  }
}

/** Whether stepping should stop: anything but a running loop waits for the person. */
export function isStopped(status: string | null | undefined): boolean {
  return loopPhase(status) !== "running" && loopPhase(status) !== "not_started";
}

type PlanRow = { id: string; steps: Array<{ required_capability: string; command_id?: string | null }> };

/** Whether the run is made of registered kinds of work (command ``kind_…``) and holds no link check, so its words are its own. */
export function isKindRun(plans: readonly PlanRow[] | null | undefined, planId: string | null | undefined): boolean {
  const steps = (plans || []).find((plan) => plan.id === planId)?.steps || [];
  return steps.some((step) => step.command_id?.startsWith("kind_")) && steps.every((step) => step.command_id !== "markdown_reference_check");
}

/** Whether the loop's plan only drafts text with a model; such a run has nothing to submit for acceptance. */
export function isDraftRun(plans: readonly PlanRow[] | null | undefined, planId: string | null | undefined): boolean {
  const steps = (plans || []).find((plan) => plan.id === planId)?.steps || [];
  return steps.length > 0 && steps.every((step) => step.required_capability === SUMMARY_CAPABILITY);
}

export type CandidateRow = { candidate_id?: string; loop_id?: string; candidate_digest?: string; verification_status?: string; approval_status?: string | null; decision?: string | null };
export type CandidateState = "VERIFICATION_FAILED" | "WAITING_STEP_UP" | "ACCEPTED" | "REJECTED";

/** ACCEPTED only when the backend recorded an APPROVE decision (made with a WebAuthn step-up). */
export function candidateState(row: CandidateRow | null | undefined): CandidateState | null {
  if (!row) return null;
  if (row.verification_status && row.verification_status !== "PASSED") return "VERIFICATION_FAILED";
  if (row.decision === "APPROVE") return "ACCEPTED";
  if (row.decision === "REJECT") return "REJECTED";
  return "WAITING_STEP_UP";
}

export type StepUp = { remote_console?: string; presence_device?: string; presence_verifier?: string; approvers?: number };

export type FailureView = { key: MessageKey; code: string; requestId: string; status: number };

/** A refusal in plain words (a message key) plus the technical code to show on demand. */
export function failureView(error: unknown): FailureView {
  if (!(error instanceof HttpError)) {
    return { key: "error.generic", code: error instanceof Error ? error.message.slice(0, 200) : String(error).slice(0, 200), requestId: "", status: 0 };
  }
  const code = error.code.split(":")[0].trim();
  const specific = `error.${code}`;
  let key: MessageKey = "error.generic";
  if (hasMessage(specific)) key = specific;
  else if (error.outcome === "WRITE_OUTCOME_UNKNOWN") key = "error.WRITE_OUTCOME_UNKNOWN";
  else if (error.outcome === "NETWORK_ERROR" || error.outcome === "REQUEST_TIMEOUT") key = "error.NETWORK_ERROR";
  else if (/^SESSION_|^CSRF_|^ORIGIN_/.test(code)) key = "error.SESSION";
  return { key, code, requestId: error.requestId, status: error.status };
}

export type MarkdownBlock =
  | { kind: "heading"; level: number; parts: InlinePart[] }
  | { kind: "paragraph"; parts: InlinePart[] }
  | { kind: "item"; parts: InlinePart[] }
  | { kind: "code"; text: string }
  | { kind: "table"; head: InlinePart[][]; rows: InlinePart[][][] };
export type InlinePart = { kind: "text"; text: string } | { kind: "bold"; parts: InlinePart[] } | { kind: "link"; text: string; target: string; relative: boolean };

// Groups 1 and 2: a link. Group 3: bold words. Neither: `code`, which keeps its stars.
const INLINE = /!?\[([^\]\n]*)\]\(\s*<?([^)\s>]+)>?(?:\s+"[^"\n]*")?\s*\)|`[^`\n]*`|(?<![\\*])\*\*(?=[^\s*])(.{1,2000}?)(?<=[^\s\\])\*\*/g;
const BOLD_MARKS = /\*\*([^*]+)\*\*/g;
const SCHEME = /^[A-Za-z][A-Za-z0-9+.-]*:/;

/** A backslash before a sign means the sign itself (CommonMark). */
const plain = (text: string): string => text.replace(/\\([!-/:-@[-`{-~])/g, "$1");
const TABLE_ROW = /^\s*\|.*\|\s*$/;
const TABLE_RULE = /^\s*\|(?:\s*:?-+:?\s*\|)+\s*$/;

function cellsOf(line: string): InlinePart[][] {
  return line.trim().slice(1, -1).split(/(?<!\\)\|/).map((cell) => inlineParts(cell.trim()));
}

export function inlineParts(line: string): InlinePart[] {
  const parts: InlinePart[] = [];
  let last = 0;
  for (const match of line.matchAll(INLINE)) {
    const index = match.index ?? 0;
    const target = match[2];
    if (!target && !match[3]) continue; // code stays in the text around it
    if (index > last) parts.push({ kind: "text", text: plain(line.slice(last, index)) });
    if (match[3]) parts.push({ kind: "bold", parts: inlineParts(match[3]) });
    else parts.push({ kind: "link", text: match[1].replace(BOLD_MARKS, "$1") || target, target, relative: !SCHEME.test(target) && !target.startsWith("#") && !target.startsWith("//") });
    last = index + match[0].length;
  }
  if (last < line.length) parts.push({ kind: "text", text: plain(line.slice(last)) });
  return parts;
}

/** A small, safe Markdown reading for the preview (headings, list items, paragraphs, fenced code, links as text). */
export function markdownBlocks(source: string): MarkdownBlock[] {
  const blocks: MarkdownBlock[] = [];
  let paragraph: string[] = [];
  let code: string[] | null = null;
  const flush = () => { if (paragraph.length) blocks.push({ kind: "paragraph", parts: inlineParts(paragraph.join(" ")) }); paragraph = []; };
  let table: InlinePart[][][] | null = null;
  let ruleAt = -1;
  const lines = source.replace(/\r\n?/g, "\n").split("\n");
  for (const [at, line] of lines.entries()) {
    if (/^\s*(```|~~~)/.test(line)) {
      if (code) { blocks.push({ kind: "code", text: code.join("\n") }); code = null; } else { flush(); code = []; }
      continue;
    }
    if (code) { code.push(line); continue; }
    if (table && TABLE_ROW.test(line)) {
      if (at !== ruleAt) table.push(cellsOf(line));
      continue;
    }
    table = null;
    if (TABLE_ROW.test(line) && TABLE_RULE.test(lines[at + 1] ?? "")) {
      flush();
      table = [];
      ruleAt = at + 1;
      blocks.push({ kind: "table", head: cellsOf(line), rows: table });
      continue;
    }
    const heading = /^(#{1,6})\s+(.*)$/.exec(line);
    const item = /^\s*(?:[-*+]|\d+[.)])\s+(.*)$/.exec(line);
    if (heading) { flush(); blocks.push({ kind: "heading", level: heading[1].length, parts: inlineParts(heading[2]) }); }
    else if (item) { flush(); blocks.push({ kind: "item", parts: inlineParts(item[1]) }); }
    else if (!line.trim()) flush();
    else paragraph.push(line.trim());
  }
  if (code) blocks.push({ kind: "code", text: code.join("\n") });
  flush();
  return blocks;
}

export function newKey(prefix: string): string {
  const bytes = new Uint8Array(12);
  globalThis.crypto.getRandomValues(bytes);
  return `${prefix}-${Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("")}`;
}

/** Sending the same content again uses the same key, so the server replays it. Changed content is a new request. */
export class RequestKeys {
  private last: { content: string; key: string } | null = null;

  constructor(private readonly prefix: string) {}

  for(...content: unknown[]): string {
    const text = JSON.stringify(content);
    if (this.last?.content !== text) this.last = { content: text, key: newKey(this.prefix) };
    return this.last.key;
  }

  /** The server has it: the next request is a new one, also with the same content. */
  done(): void {
    this.last = null;
  }
}

/**
 * Whether 產生計畫 can submit. The project <select> is `required` and controlled: until the project list has loaded,
 * it has no <option> for the chosen project, so its value is "" and the browser's form validation silently refuses
 * the submit. The button stays disabled until the chosen project is one of the loaded options.
 */
export function canMakePlan(input: { projects: readonly { id: string }[] | null | undefined; projectId: string;
  available: boolean; busy: boolean }): boolean {
  return !input.busy && input.available && Boolean(input.projectId)
    && (input.projects || []).some((project) => project.id === input.projectId);
}
