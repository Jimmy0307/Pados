// SPDX-License-Identifier: AGPL-3.0-only
// Research campaigns (pados.research_campaigns). The dossier has the fields of the kind RESEARCH_REPORT, so its form is
// drawn from that schema; what may be asked for next, and why not, is decided on the server.
import { controlRequest } from "./control-actions";
import type { ControlAuth } from "./control-auth";
import { outputFile } from "./files";
import { loopOutputs } from "./run-outputs";
import { documentsOf, rowsOf, sentInputs, type KindInputs, type TableRow, type WorkKindView } from "./work-kinds";
import type { RequestRun } from "./work-types";

export const REPORT_KIND = "RESEARCH_REPORT";
export const FIND_KIND = "RESEARCH_FIND_PASSAGES";
export const STEP_KINDS = [FIND_KIND, "RESEARCH_EVIDENCE_TABLE", "RESEARCH_COMPARISON", "SUMMARIZE", REPORT_KIND] as const;
/** The question and its criteria belong to the goal, where they are confirmed. */
const OF_THE_GOAL = ["question", "criteria"];
const AT_CREATION = ["hypotheses", "documents", "enough_quotes", "budget_steps", "language"];

export type CampaignSummary = {
  goal_id: string; project_id: string; question: string; criteria: string[]; status: string; closed: boolean; confirmed: boolean; content_hash: string; last_day: string | null;
  used: number; budget: number; enough: number; hypotheses: number; documents: number; evidence: number;
};
export type CampaignStep = { request_id: string; kind: string; asked_at: string; state: "WAITING_APPROVAL" | "APPROVED" | "STARTED" | "NOT_RUN"; loop_id: string | null; loop_status: string | null };
export type Campaign = CampaignSummary & { revision: number; dossier: KindInputs; judged: Record<string, number>; steps: CampaignStep[]; refusals: Record<string, string | null> };
export type Passage = { hypothesis: string; quote: string; terms: string[]; anchor: { document_id: string; version: number; title: string; place: string; passage: number } };

export function dossierKind(kinds: readonly WorkKindView[], creating: boolean): WorkKindView | undefined {
  const kind = kinds.find((item) => item.id === REPORT_KIND);
  return kind && { ...kind, inputs: kind.inputs.filter((field) => creating ? AT_CREATION.includes(field.name) : !OF_THE_GOAL.includes(field.name)) };
}

/** A new hypothesis takes the next free number; a new quote starts as not judged, whatever the row above says. */
export function tidy(before: KindInputs, after: KindInputs): KindInputs {
  const taken = new Set<string>();
  const hypotheses = rowsOf(after.hypotheses).map((row) => {
    const key = !taken.has(row.key) ? row.key : [1, 2, 3, 4, 5, 6, 7, 8].map((number) => `H${number}`).find((one) => !taken.has(one) && !rowsOf(after.hypotheses).some((other) => other.key === one)) ?? row.key;
    taken.add(key);
    return key === row.key ? row : { ...row, key };
  });
  const evidence = rowsOf(after.evidence);
  const grown = evidence.length > rowsOf(before.evidence).length;
  const judged = evidence.map((row, at) => grown && at === evidence.length - 1 && !row.quote ? { ...row, stance: "OPEN" } : row);
  return { ...after, hypotheses, ...(after.evidence ? { evidence: judged } : {}) };
}

/** The passage as an evidence row of this dossier, or null when its document or that version is not in it. */
export function asEvidence(passage: Passage, dossier: KindInputs): TableRow | null {
  const place = documentsOf(dossier.documents).findIndex((item) => item.document_id === passage.anchor.document_id && item.version === passage.anchor.version);
  return place < 0 ? null : { hypothesis: passage.hypothesis, document: `D${place + 1}`, quote: passage.quote, stance: "OPEN", passage: String(passage.anchor.passage), note: "" };
}

export const hasQuote = (dossier: KindInputs, row: TableRow): boolean =>
  rowsOf(dossier.evidence).some((one) => one.quote === row.quote && one.document === row.document && one.hypothesis === row.hypothesis);

export const addEvidence = (dossier: KindInputs, row: TableRow): KindInputs =>
  ({ ...dossier, evidence: [...rowsOf(dossier.evidence).filter((one) => one.quote?.trim()), row] });

/** The same words as the last saved ones, however empty rows and fields are written. */
export const sameDossier = (kind: WorkKindView | undefined, a: KindInputs, b: KindInputs): boolean =>
  JSON.stringify(sentInputs(kind, a)) === JSON.stringify(sentInputs(kind, b));

type Fetcher = typeof fetch | undefined;
const id = (value: string): string => encodeURIComponent(value);
const root = (projectId: string): string => `/control/projects/${id(projectId)}/research`;
const send = <T>(auth: ControlAuth, path: string, body: unknown, f?: Fetcher): Promise<T> => controlRequest<T>(path, auth, { method: "POST", body: JSON.stringify(body) }, f);

export const listCampaigns = (auth: ControlAuth, projectId: string, f?: Fetcher): Promise<CampaignSummary[]> =>
  controlRequest<{ campaigns?: CampaignSummary[] }>(root(projectId), auth, {}, f).then(({ campaigns }) => campaigns ?? []);
export const readCampaign = (auth: ControlAuth, projectId: string, goalId: string, f?: Fetcher): Promise<Campaign> =>
  controlRequest<{ campaign: Campaign }>(`${root(projectId)}/${id(goalId)}`, auth, {}, f).then(({ campaign }) => campaign);
export type NewCampaign = KindInputs & { question: string };
export const createCampaign = (auth: ControlAuth, projectId: string, body: NewCampaign, criteria: string[], lastDay: string, key: string, f?: Fetcher): Promise<Campaign> =>
  send<{ campaign: Campaign }>(auth, root(projectId), { ...body, criteria, last_day: lastDay || null, idempotency_key: key }, f).then(({ campaign }) => campaign);
export const saveDossier = (auth: ControlAuth, campaign: Campaign, dossier: KindInputs, f?: Fetcher): Promise<Campaign> =>
  send<{ campaign: Campaign }>(auth, `${root(campaign.project_id)}/${id(campaign.goal_id)}/edit`, { ...dossier, expected_revision: campaign.revision }, f).then((answer) => answer.campaign);
export const askStep = (auth: ControlAuth, campaign: Campaign, kind: string, key: string, f?: Fetcher): Promise<RequestRun> =>
  send<{ run: RequestRun }>(auth, `${root(campaign.project_id)}/${id(campaign.goal_id)}/steps`, { kind, expected_revision: campaign.revision, idempotency_key: key }, f).then(({ run }) => run);

/** What "find passages" wrote, or null while the run has no such file. */
export async function readPassages(auth: ControlAuth, loopId: string): Promise<Passage[] | null> {
  const file = (await loopOutputs(auth, loopId)).find((item) => item.name === "passages.json");
  if (!file) return null;
  const found = JSON.parse(new TextDecoder().decode((await outputFile(auth, file.job_id, file.name)).data)) as { passages?: Passage[] };
  return found.passages ?? [];
}
