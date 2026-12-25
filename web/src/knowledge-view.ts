// SPDX-License-Identifier: AGPL-3.0-only
// Pure rules of the Knowledge page: what a file input accepts, what is refused before an upload, and how a job reads.
import { hasMessage, type MessageKey, type Translate } from "./i18n";
import type { Embedding, Evidence, Job, KnowledgeFormat } from "./knowledge-api";
import type { Classification } from "./providers-api";
import { CLASSIFICATIONS } from "./providers-view";

export const POLL_MS = 1500;

export function acceptList(formats: KnowledgeFormat[]): string {
  return formats.flatMap((format) => format.extensions).join(",");
}

/** Drawings that are well known and not read: the message says what to do instead of only "not accepted". */
const NOT_READ: readonly [string, MessageKey][] = [[".dwg", "error.KNOWLEDGE_DWG_NOT_READ"], [".dwt", "error.KNOWLEDGE_DWG_NOT_READ"],
  [".step", "error.KNOWLEDGE_STEP_NOT_READ"], [".stp", "error.KNOWLEDGE_STEP_NOT_READ"]];

/** The same rule as the server's, so a file that cannot be accepted is not sent at all. ``null`` means: send it. */
export function refusedFile(file: { name: string; size: number }, formats: KnowledgeFormat[]): MessageKey | null {
  const name = file.name.toLowerCase();
  const format = formats.find((item) => item.extensions.some((extension) => name.endsWith(extension)));
  if (!format) return NOT_READ.find(([extension]) => name.endsWith(extension))?.[1] ?? "error.KNOWLEDGE_FORMAT_UNSUPPORTED";
  if (file.size === 0) return "error.KNOWLEDGE_FILE_EMPTY";
  return file.size > format.max_bytes ? "error.KNOWLEDGE_FILE_TOO_LARGE" : null;
}

/** The levels a document may have in this project: the project's own level, or a stricter one. */
export function allowedLevels(project: Classification): Classification[] {
  return CLASSIFICATIONS.slice(CLASSIFICATIONS.indexOf(project));
}

export function isLower(next: Classification, current: Classification): boolean {
  return CLASSIFICATIONS.indexOf(next) < CLASSIFICATIONS.indexOf(current);
}

/** Why the project should be indexed again, or ``null`` when the usable model has read every passage. */
export function indexOffer(embedding: Embedding): MessageKey | null {
  const { index, state } = embedding;
  if (state !== "READY" || !index || index.indexed >= index.passages) return null;
  return index.other_model > 0 ? "knowledge.meaning.otherModel" : "knowledge.meaning.incomplete";
}

export function isOpen(job: Job): boolean {
  return job.status === "QUEUED" || job.status === "RUNNING";
}

export function jobText(job: Job, t: Translate): string {
  if (job.status === "FAILED") return codeText(job.error_code, t);
  if (job.status === "SUCCEEDED") return job.outcome ? labelled("knowledge.outcome", job.outcome, t) : t("knowledge.outcome.DONE");
  if (job.status === "CANCELLED") {
    if (job.kind === "REINDEX") return t("knowledge.job.cancelled.index");
    return t(job.outcome ? "knowledge.job.cancelled.stored" : "knowledge.job.cancelled");
  }
  const stage = labelled("knowledge.stage", job.stage, t);
  return job.progress.total > 0 ? `${stage} ${job.progress.done}/${job.progress.total}` : stage;
}

export function codeText(code: string | null, t: Translate): string {
  const key = `error.${code ?? ""}`;
  return hasMessage(key) ? t(key) : t("error.generic");
}

/** ``prefix.VALUE`` when it is a message, otherwise the value as the server sent it. */
export function labelled(prefix: string, value: string, t: Translate): string {
  const key = `${prefix}.${value}`;
  return hasMessage(key) ? t(key) : value;
}

const PAGE_NOTES: Record<string, [MessageKey, MessageKey]> = {
  NO_TEXT_ON_PAGES: ["knowledge.pages.empty.one", "knowledge.pages.empty.many"],
  PAGE_FONTS_MISSING: ["knowledge.pages.font.one", "knowledge.pages.font.many"],
};

/** A warning is ``CODE`` or ``CODE:detail``; about pages ``CODE:count:pages`` (``NO_TEXT_ON_PAGES:3:3,7-8``). */
export function warningText(warning: string, t: Translate): string {
  const [code, detail] = [warning.split(":")[0], warning.split(":").slice(1).join(":")];
  const [count, pages] = detail.split(":");
  if (PAGE_NOTES[code] && pages) return t(PAGE_NOTES[code][count === "1" ? 0 : 1], { count, pages: pages.replaceAll(",", ", ") });
  const text = labelled("knowledge.warning", code, t);
  return detail ? `${text} (${detail})` : text;
}

/** A finished import lies in a closed list, so the list says how many of them have pages without text. */
export function withEmptyPages(jobs: Job[]): number {
  return jobs.filter((job) => job.warnings.some((warning) => warning.startsWith("NO_TEXT_ON_PAGES:"))).length;
}

export function parseTags(value: string): string[] {
  return [...new Set(value.split(/[,，、]/).map((tag) => tag.trim()).filter(Boolean))];
}

/** The unit's text around the quotation. Offsets are Unicode code points, as the server counts them. */
export function quoteParts(evidence: Evidence): { before: string; quote: string; after: string } {
  const points = Array.from(evidence.text);
  return { before: points.slice(0, evidence.start).join(""), quote: points.slice(evidence.start, evidence.end).join(""), after: points.slice(evidence.end).join("") };
}
