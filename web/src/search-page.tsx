// SPDX-License-Identifier: AGPL-3.0-only
// 搜尋 (Search): one word list over the names of projects, goals, tasks, documents, results and memory records.
import { useState, type FormEvent, type ReactElement } from "react";
import { hasControlAuth } from "./control-auth";
import { useT, type Translate } from "./i18n";
import type { OpenItem } from "./item-links";
import { searchAll } from "./planning-api";
import { SEARCH_KINDS, type SearchAnswer, type SearchHit, type SearchKind } from "./planning-types";
import { listAllProjects } from "./product-api";
import { useLoad } from "./product-load";
import { Disabled, Empty, Loading, Section } from "./product-ui";
import { codeText, PageTitle, useAction, WorkFailed, type Access } from "./work-ui";

export type SearchOpen = { onOpenGoal: OpenItem; onOpenRun: (projectId: string, loopId: string) => void; onOpenProject: (projectId: string) => void; onOpenKnowledge: (projectId: string) => void; onOpenMemory: () => void };

/** Where a hit is shown. The goal page only lists active projects, so one of an archived project opens the project. */
export function openHit(kind: SearchKind, hit: SearchHit, open: SearchOpen): void {
  if (kind === "memory") open.onOpenMemory();
  else if (kind === "documents") open.onOpenKnowledge(hit.project_id);
  else if (kind === "projects" || kind === "files" || hit.project_archived) open.onOpenProject(hit.project_id);
  else if (kind === "results" && hit.loop_id) open.onOpenRun(hit.project_id, hit.loop_id);
  else if (hit.goal_id) open.onOpenGoal(hit.project_id, hit.goal_id, kind === "tasks" ? hit.id : undefined);
}

const place = (t: Translate, kind: SearchKind, hit: SearchHit): string => {
  const name = kind === "projects" ? "" : hit.project_name;
  return [name, hit.project_archived ? t("planning.archived") : ""].filter(Boolean).join(" · ");
};

export function SearchPage({ auth, onSessionLost, ...open }: Access & SearchOpen): ReactElement {
  const t = useT();
  const allowed = hasControlAuth(auth);
  const action = useAction(onSessionLost);
  const [query, setQuery] = useState("");
  const [projectId, setProjectId] = useState("");
  const [answer, setAnswer] = useState<SearchAnswer | null>(null);
  const projects = useLoad(allowed ? () => listAllProjects(auth) : null, [auth, allowed], onSessionLost);
  if (!allowed) return <Disabled reason={t("auth.required")} />;
  const submit = (event: FormEvent): void => { event.preventDefault(); void action.run(async () => { setAnswer(null); setAnswer(await searchAll(auth, query.trim(), projectId || null)); }); };
  return <>
    <PageTitle title="search.title" detail="search.detail" />
    <form className="work-fields search-form" role="search" onSubmit={submit}>
      <label className="work-field">{t("search.words")}<input className="control-input" type="search" name="search-query" maxLength={100} value={query} onChange={(event) => setQuery(event.target.value)} /></label>
      <label className="work-field">{t("search.where")}<select className="control-input" name="search-project" value={projectId} onChange={(event) => setProjectId(event.target.value)}>
        <option value="">{t("search.everywhere")}</option>{(projects.data?.projects ?? []).map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}</select></label>
      <div className="product-actions"><button className="control-button product-primary" type="submit" disabled={action.busy || !query.trim()}>{t("search.go")}</button></div>
    </form>
    {action.busy && <Loading />}
    {Boolean(action.error) && <WorkFailed error={action.error} />}
    <div role="status" aria-live="polite">{answer && <Total answer={answer} />}</div>
    {answer && SEARCH_KINDS.filter((kind) => answer.groups[kind].length || answer.unavailable[kind]).map((kind) => <Hits key={kind} kind={kind} answer={answer} open={open} />)}
  </>;
}

function Total({ answer }: { answer: SearchAnswer }): ReactElement {
  const t = useT();
  const count = SEARCH_KINDS.reduce((sum, kind) => sum + answer.groups[kind].length, 0);
  return count ? <p className="control-muted">{t("search.count", { count, query: answer.query })}</p> : <Empty messageKey="search.none" />;
}

function Hits({ kind, answer, open }: { kind: SearchKind; answer: SearchAnswer; open: SearchOpen }): ReactElement {
  const t = useT();
  const problem = answer.unavailable[kind];
  return <Section title={t(`search.kind.${kind}`)} testId={`search-${kind}`}>
    {problem && <p className="work-note">{t("search.unavailable", { reason: codeText(t, "error", problem) })}</p>}
    <ul className="product-doc-list">{answer.groups[kind].map((hit) => <li key={`${hit.project_id}:${hit.id}`}><span className="today-item"><button className="link-button work-open" type="button" onClick={() => openHit(kind, hit, open)}>{hit.title}</button>
      <small>{place(t, kind, hit)}</small></span></li>)}</ul>
    {answer.more.includes(kind) && <p className="control-muted">{t("search.more")}</p>}
  </Section>;
}
