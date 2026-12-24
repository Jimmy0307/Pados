// SPDX-License-Identifier: AGPL-3.0-only
// The first steps of a new installation, each computed from what the server answers now: nothing is remembered as "done".
// A step that cannot be checked says so; it is never shown as finished.
import { hasControlAuth, isSessionAuth, type ControlAuth } from "./control-auth";
import type { MessageKey } from "./i18n";
import { listKeys } from "./keys-api";
import { listDocuments } from "./knowledge-api";
import type { Page } from "./navigation";
import { listProjects } from "./product-api";
import { listModels, type ModelStep } from "./runtime-api";
import { listGoals } from "./work-api";

export type StepState = "done" | "open" | "unknown";
export type StepId = "pair" | "key" | "project" | "document" | "model" | "goal";
export type FirstStep = { id: StepId; state: StepState; page: Page; label: MessageKey; detail: MessageKey };
/** ``null``: the server did not answer this question. */
export type Facts = { paired: boolean; projects: number | null; documents: number | null; goals: number | null; models: readonly ModelStep[] | null; /** Confirmed security keys; only a paired browser can ask. */ keys: number | null };

export const NOTHING_KNOWN: Facts = { paired: false, projects: null, documents: null, goals: null, models: null, keys: null };
/** How many projects are asked for a document and a goal before the step is called open. */
const ASKED_PROJECTS = 5;

const counted = (count: number | null): StepState => (count === null ? "unknown" : count > 0 ? "done" : "open");

function modelStep(models: Facts["models"]): Pick<FirstStep, "state" | "detail"> {
  if (models === null) return { state: "unknown", detail: "first.model.detail" };
  if (models.includes("READY")) return { state: "done", detail: "first.model.detail" };
  const next = (["AUTHORIZE", "REGISTER", "MEASURE"] as const).find((step) => models.includes(step));
  return { state: "open", detail: next ? `first.model.${next}` : "first.model.detail" };
}

export function firstSteps(facts: Facts): FirstStep[] {
  return [
    { id: "pair", state: facts.paired ? "done" : "open", page: "identity", label: "first.pair", detail: "first.pair.detail" },
    { id: "key", state: counted(facts.keys), page: "identity", label: "first.key", detail: "first.key.detail" },
    { id: "project", state: counted(facts.projects), page: "product", label: "first.project", detail: "first.project.detail" },
    { id: "document", state: counted(facts.documents), page: "knowledge", label: "first.document", detail: "first.document.detail" },
    { id: "model", page: "models", label: "first.model", ...modelStep(facts.models) },
    { id: "goal", state: counted(facts.goals), page: "goals", label: "first.goal", detail: "first.goal.detail" },
  ];
}

const orNull = <T>(answer: Promise<T>): Promise<T | null> => answer.catch(() => null);

/** The largest count found; ``null`` only when no project could be asked. Stops at the first project that has one. */
async function anyIn(projects: readonly string[], count: (project: string) => Promise<number>): Promise<number | null> {
  let known: number | null = projects.length === 0 ? 0 : null;
  for (const project of projects) {
    const found = await orNull(count(project));
    if (found) return found;
    if (found === 0) known = 0;
  }
  return known;
}

export async function readFacts(auth: ControlAuth, project: string | undefined, fetcher?: typeof fetch): Promise<Facts> {
  if (!hasControlAuth(auth)) return NOTHING_KNOWN;
  const [listed, overview, keys] = await Promise.all([orNull(listProjects(auth, fetcher)), orNull(listModels(auth, fetcher)), isSessionAuth(auth) ? orNull(listKeys(auth, fetcher)) : null]);
  const ids = listed?.projects.map((item) => item.id) ?? null;
  const asked = ids && [...new Set([...(project && ids.includes(project) ? [project] : []), ...ids])].slice(0, ASKED_PROJECTS);
  const [documents, goals] = asked ? await Promise.all([
    anyIn(asked, async (id) => (await listDocuments(auth, id, false, 0, 1, fetcher)).total),
    anyIn(asked, async (id) => (await listGoals(auth, id, fetcher)).goals.length),
  ]) : [null, null];
  return { paired: true, projects: ids?.length ?? null, documents, goals, models: overview?.models?.map((model) => model.next.step) ?? null,
    keys: keys?.keys?.filter((key) => key.status === "ACTIVE").length ?? null };
}
