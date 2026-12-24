// SPDX-License-Identifier: AGPL-3.0-only
// The kinds of work PADOS can run, as the server describes them (pados.work_kinds): the web draws every form from that
// schema and names no kind itself, so a pack that registers a kind needs no change here. The server checks all of it again.
import { controlRequest } from "./control-actions";
import type { ControlAuth } from "./control-auth";
import type { Locale } from "./i18n";
import type { RequestRun } from "./work-types";

export type Label = { zh: string; en: string };
export type KindChoice = { value: string; label: Label };
export type KindColumn = { name: string; label: Label; choices: KindChoice[]; required: boolean; maximum: number };
export type KindField = {
  name: string; kind: "DOCUMENTS" | "TEXT" | "CHOICE" | "TABLE" | "PICTURES" | "NUMBER"; label: Label; maximum: number; minimum?: number; help: Label | null; required: boolean;
  formats: string[]; choices: KindChoice[]; columns: KindColumn[];
};
export type WorkKindView = {
  id: string; version: string; label: Label; help: Label; runs: "LINK_CHECK" | "LOCAL_MODEL" | "TOOL"; acceptable: boolean;
  inputs: KindField[]; outputs: Array<{ name: string; media_type: string; label: Label }>; refusal: string | null;
};
export type DocumentRef = { document_id: string; version: number; title?: string };
export type PictureRef = { path: string };
export type TableRow = Record<string, string>;
export type KindValue = string | DocumentRef[] | PictureRef[] | TableRow[];
export type KindInputs = Record<string, KindValue>;

export const CHECK_KIND = "CHECK_LINKS";
export const ONE_LINE = 1000;  // SHORT_TEXT of the server: a longer text field has lines whose first characters count
export const SUMMARY_KIND = "SUMMARIZE";

export const labelText = (label: Label | null | undefined, locale: Locale): string => label ? (locale === "en" ? label.en : label.zh) : "";
export const emptyRow = (field: KindField): TableRow => Object.fromEntries(field.columns.map((column) => [column.name, column.choices[0]?.value ?? ""]));
export const documentsOf = (value: KindValue | undefined): DocumentRef[] => Array.isArray(value) ? (value as DocumentRef[]).filter((item) => typeof item.document_id === "string") : [];
export const picturesOf = (value: KindValue | undefined): PictureRef[] => Array.isArray(value) ? (value as PictureRef[]).filter((item) => typeof item.path === "string") : [];
export const rowsOf = (value: KindValue | undefined): TableRow[] => Array.isArray(value) ? value as TableRow[] : [];

/** What a new form starts with: the first choice, and one empty row in a table. */
export function emptyInputs(kind: WorkKindView | undefined): KindInputs {
  return Object.fromEntries((kind?.inputs ?? []).map((field) =>
    [field.name, field.kind === "CHOICE" ? field.choices[0]?.value ?? "" : field.kind === "TABLE" ? [emptyRow(field)] : field.kind === "DOCUMENTS" ? [] : ""]));
}

/** A row counts when the person typed something; a chosen list value alone is not something typed. */
const typed = (field: KindField, row: TableRow): boolean => field.columns.some((column) => !column.choices.length && Boolean(row[column.name]?.trim()));

/** The typed values as the server takes them: references without the shown title, and no empty rows or fields. */
export function sentInputs(kind: WorkKindView | undefined, values: KindInputs): KindInputs {
  const found = (kind?.inputs ?? []).map((field): [string, KindValue] => {
    const value = values[field.name];
    if (field.kind === "DOCUMENTS") return [field.name, documentsOf(value).map(({ document_id, version }) => ({ document_id, version }))];
    if (field.kind === "PICTURES") return [field.name, picturesOf(value).map(({ path }) => ({ path }))];
    if (field.kind === "TABLE") return [field.name, rowsOf(value).filter((row) => typed(field, row))
      .map((row) => Object.fromEntries(field.columns.filter((column) => row[column.name]?.trim()).map((column) => [column.name, row[column.name].trim()])))];
    if (typeof value !== "string" || !value.trim()) return [field.name, ""];
    // A pasted table may start with an empty cell, and Markdown with an indented line: only one-line fields are trimmed.
    return [field.name, field.kind === "TEXT" && field.maximum > ONE_LINE ? value.trimEnd() : value.trim()];
  });
  return Object.fromEntries(found.filter(([, value]) => value.length > 0));
}

/** As the server reads it: plain digits, at most nine decimals, inside the range of the field. */
export function numberReady(field: KindField, text: string): boolean {
  return /^-?\d{1,12}(\.\d{1,9})?$/.test(text) && Number(text) >= (field.minimum ?? 0) && Number(text) <= field.maximum;
}

export function inputsReady(kind: WorkKindView | undefined, values: KindInputs): boolean {
  const sent = sentInputs(kind, values);
  return Boolean(kind) && (kind?.inputs ?? []).every((field) => {
    const value = sent[field.name];
    if (!value) return !field.required;
    if (field.kind === "NUMBER") return typeof value === "string" && numberReady(field, value);
    return field.kind !== "TABLE" || rowsOf(value).every((row) => field.columns.every((column) => !column.required || Boolean(row[column.name])));
  });
}

type Fetcher = typeof fetch | undefined;
const id = (value: string): string => encodeURIComponent(value);
const post = <T>(auth: ControlAuth, path: string, body: unknown, f?: Fetcher): Promise<T> => controlRequest<T>(path, auth, { method: "POST", body: JSON.stringify(body) }, f);

export const listKinds = (auth: ControlAuth, projectId: string, f?: Fetcher): Promise<{ kinds: WorkKindView[]; problems: string[] }> =>
  controlRequest<{ kinds?: WorkKindView[]; problems?: string[] }>(`/control/work-kinds${projectId ? `?project_id=${id(projectId)}` : ""}`, auth, {}, f)
    .then(({ kinds, problems }) => ({ kinds: kinds ?? [], problems: problems ?? [] }));

export type WorkAsk = { title: string; text: string; work_kind: string; inputs: KindInputs; draft_id?: string };
/** Stores the request and asks for its approval, in one step on the server; the same key is the same request. */
export const askForWork = (auth: ControlAuth, projectId: string, ask: WorkAsk, key: string, f?: Fetcher): Promise<{ run: RequestRun }> =>
  post(auth, `/control/projects/${id(projectId)}/work-requests`, { ...ask, idempotency_key: key }, f);
export const requestRun = (auth: ControlAuth, requestId: string, f?: Fetcher): Promise<{ run: RequestRun }> =>
  controlRequest(`/control/work-requests/${id(requestId)}/run`, auth, {}, f);
/** Puts a task from the phone aside; the server refuses it for a request that has an approval. */
export const dismissDraft = (auth: ControlAuth, requestId: string, f?: Fetcher): Promise<{ run: RequestRun }> => post(auth, `/control/work-requests/${id(requestId)}/dismiss`, {}, f);

const LED_NOWHERE: ReadonlySet<string> = new Set(["REFUSED", "APPROVAL_EXPIRED", "NO_APPROVAL", "PARTIALLY_COMPLETED", "FAILED_TERMINAL", "CANCELLED", "TIMED_OUT"]);
/** The task from the phone that a copy of this request may still complete: only when this request led nowhere. */
export const openDraftOf = (run: RequestRun): string | undefined =>
  run.draft_id && (LED_NOWHERE.has(run.state) || LED_NOWHERE.has(run.loop_status ?? "")) ? run.draft_id : undefined;

export const askAgain = (auth: ControlAuth, requestId: string, f?: Fetcher): Promise<{ run: RequestRun }> => post(auth, `/control/work-requests/${id(requestId)}/plan`, {}, f);
export const startRequest = (auth: ControlAuth, requestId: string, f?: Fetcher): Promise<{ run: RequestRun }> => post(auth, `/control/work-requests/${id(requestId)}/start`, {}, f);
