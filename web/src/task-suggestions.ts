// SPDX-License-Identifier: AGPL-3.0-only
// Tasks a local model proposed for a goal. They live only in this page: the server stores the rows a person chose.
import type { WorkKindView } from "./work-kinds";

export type SuggestedTask = { key: string; title: string; description: string; work_kind: string | null; depends_on: string[] };
export type Suggestions = { authority: "DRAFT_OF_A_MODEL"; model: string; tasks: SuggestedTask[]; dependencies_left_out: number };
export type SuggestionRow = SuggestedTask & { chosen: boolean };

export const suggestionRows = (found: Suggestions): SuggestionRow[] => found.tasks.map((task) => ({ ...task, chosen: false }));

/** A kind that cannot be saved without inputs, or not at all now; its row is saved without a kind. */
export function kindNeedsMore(kinds: readonly WorkKindView[], kindId: string | null): boolean {
  if (!kindId) return false;
  const kind = kinds.find((item) => item.id === kindId);
  return !kind || Boolean(kind.refusal) || kind.inputs.some((field) => field.required);
}

/** The chosen rows as the server takes them. A dependency on a row that is not saved is left out with that row. */
export function chosenTasks(rows: readonly SuggestionRow[], kinds: readonly WorkKindView[]): SuggestedTask[] {
  const chosen = rows.filter((row) => row.chosen);
  const keys = new Set(chosen.map((row) => row.key));
  return chosen.map((row) => ({
    key: row.key, title: row.title.trim(), description: row.description.trim(), work_kind: kindNeedsMore(kinds, row.work_kind) ? null : row.work_kind,
    depends_on: row.depends_on.filter((key) => keys.has(key)),
  }));
}

export const rowsReady = (rows: readonly SuggestionRow[]): boolean => rows.some((row) => row.chosen) && rows.every((row) => !row.chosen || Boolean(row.title.trim()));
