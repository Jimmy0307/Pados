// SPDX-License-Identifier: AGPL-3.0-only
// 搜尋 (Search): the names of projects, goals, tasks, documents, results and memory records, and beside them the text inside
// documents and memory records. A hit opens the item itself. The words, once searched for, are in the page address.
import { useState, type FormEvent, type ReactElement } from "react";
import { useAddressWords } from "./address-words";
import { hasControlAuth } from "./control-auth";
import { useT, type Translate } from "./i18n";
import type { OpenItem } from "./item-links";
import { searchAll, searchText } from "./planning-api";
import { memoryWay } from "./memory-meaning";
import { SEARCH_KINDS, type MemoryText, type PassageText, type SearchAnswer, type SearchHit, type SearchKind, type TextAnswer } from "./planning-types";
import { listAllProjects } from "./product-api";
import { useLoad } from "./product-load";
import { Chip, Disabled, Empty, Loading, Section } from "./product-ui";
import type { Classification } from "./providers-api";
import { statusText } from "./status-label";
import { codeText, PageTitle, WorkFailed, type Access } from "./work-ui";

export type SearchOpen = {
  onOpenGoal: OpenItem; onOpenRun: (projectId: string, loopId: string) => void; onOpenProject: (projectId: string, document?: string) => void;
  onOpenKnowledge: (projectId: string, document: string) => void; onOpenMemory: (projectId: string, memory: string) => void;
};
type SearchPageProps = Access & SearchOpen & { words: string; project: string | null; visit: number; onSearch: (words: string, project: string | null) => void };
const LEVELS: readonly Classification[] = ["PUBLIC", "INTERNAL", "CONFIDENTIAL", "RESTRICTED"];

/** Where a hit is shown. The work pages list active projects only, so one of an archived project opens the project. */
export function openHit(kind: SearchKind, hit: SearchHit, open: SearchOpen): void {
  if (kind === "results" && hit.loop_id) open.onOpenRun(hit.project_id, hit.loop_id);
  else if (kind === "files") open.onOpenProject(hit.project_id, hit.path);
  else if (kind === "projects" || hit.project_archived) open.onOpenProject(hit.project_id);
  else if (kind === "memory") open.onOpenMemory(hit.project_id, hit.id);
  else if (kind === "documents") open.onOpenKnowledge(hit.project_id, hit.id);
  else if (hit.goal_id) open.onOpenGoal(hit.project_id, hit.goal_id, kind === "tasks" ? hit.id : undefined);
}

const place = (t: Translate, kind: SearchKind, hit: SearchHit): string => {
  const name = kind === "projects" ? "" : hit.project_name;
  return [name, hit.project_archived ? t("planning.archived") : ""].filter(Boolean).join(" · ");
};

export function SearchPage({ auth, onSessionLost, words, project, visit, onSearch, ...open }: SearchPageProps): ReactElement {
  const t = useT();
  const allowed = hasControlAuth(auth);
  const [query, setQuery] = useAddressWords(words);
  const [projectId, setProjectId] = useAddressWords(project ?? "");
  const [ceiling, setCeiling] = useState<Classification>("RESTRICTED");
  const projects = useLoad(allowed ? () => listAllProjects(auth) : null, [auth, allowed], onSessionLost);
  // ``visit``: the same words sent again search again.
  const names = useLoad(allowed && words ? () => searchAll(auth, words, project) : null, [auth, allowed, words, project, visit], onSessionLost);
  if (!allowed) return <Disabled reason={t("auth.required")} />;
  const submit = (event: FormEvent): void => { event.preventDefault(); onSearch(query.trim(), projectId || null); };
  return <>
    <PageTitle title="search.title" detail="search.detail" />
    <form className="work-fields search-form" role="search" onSubmit={submit}>
      <label className="work-field">{t("search.words")}<input className="control-input" type="search" name="search-query" maxLength={100} value={query} onChange={(event) => setQuery(event.target.value)} /></label>
      <label className="work-field">{t("search.where")}<select className="control-input" name="search-project" value={projectId} onChange={(event) => setProjectId(event.target.value)}>
        <option value="">{t("search.everywhere")}</option>{(projects.data?.projects ?? []).map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}</select></label>
      <div className="product-actions"><button className="control-button product-primary" type="submit" disabled={!query.trim()}>{t("search.go")}</button></div>
    </form>
    {words && <>
      <h2 className="search-part">{t("search.names")}</h2>
      {names.loading && <Loading />}
      {Boolean(names.error) && <WorkFailed error={names.error} onRetry={names.reload} />}
      <div role="status" aria-live="polite">{names.data && !names.loading && <Total answer={names.data} />}</div>
      {names.data && !names.loading && SEARCH_KINDS.filter((kind) => names.data?.groups[kind].length || names.data?.unavailable[kind]).map((kind) => <Hits key={kind} kind={kind} answer={names.data as SearchAnswer} open={open} />)}
      <InText auth={auth} onSessionLost={onSessionLost} words={words} project={project} visit={visit} ceiling={ceiling} onCeiling={setCeiling} open={open} />
    </>}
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

type InTextProps = Access & { words: string; project: string | null; visit: number; ceiling: Classification; onCeiling: (level: Classification) => void; open: SearchOpen };

function InText({ auth, onSessionLost, words, project, visit, ceiling, onCeiling, open }: InTextProps): ReactElement {
  const t = useT();
  const found = useLoad(() => searchText(auth, words, project, ceiling), [auth, words, project, ceiling, visit], onSessionLost);
  const answer = found.loading ? null : found.data;
  return <>
    <h2 className="search-part">{t("search.text")}</h2>
    <p className="control-muted">{t("search.text.detail")}</p>
    <label className="work-field search-level">{t("search.text.level")}<select className="control-input" name="search-level" value={ceiling} onChange={(event) => onCeiling(event.target.value as Classification)}>
      {LEVELS.map((level) => <option key={level} value={level}>{statusText(t, level)}</option>)}</select></label>
    {found.loading && <Loading />}
    {Boolean(found.error) && <WorkFailed error={found.error} onRetry={found.reload} />}
    {answer && <>
      <Notes answer={answer} />
      <Section title={t("search.text.documents")} testId="search-text-documents">
        {answer.unavailable.documents ? <p className="work-note">{t("search.unavailable", { reason: codeText(t, "error", answer.unavailable.documents) })}</p> : !answer.documents.length && <Empty messageKey="search.text.none" />}
        <ul className="product-doc-list search-passages">{answer.documents.map((hit) => <PassageRow key={hit.id} hit={hit} onOpen={() => hit.project_archived ? open.onOpenProject(hit.project_id) : open.onOpenKnowledge(hit.project_id, hit.document_id)} />)}</ul>
      </Section>
      <Section title={t("search.text.memories")} testId="search-text-memories">
        <p className="control-muted" data-testid="search-memory-way">{memoryWay(t, answer.memory_search)}</p>
        {!answer.memories.length && <Empty messageKey="search.text.none" />}
        <ul className="product-doc-list search-passages">{answer.memories.map((hit) => <MemoryRow key={hit.id} hit={hit} onOpen={() => hit.project_archived ? open.onOpenProject(hit.project_id) : open.onOpenMemory(hit.project_id, hit.id)} />)}</ul>
      </Section></>}
  </>;
}

/** What was left out, and why: a level above the chosen one, the time, or more hits than are shown. */
function Notes({ answer }: { answer: TextAnswer }): ReactElement {
  const t = useT();
  const { withheld } = answer;
  return <div role="status">
    {withheld.documents + withheld.projects > 0 && <p className="work-note" data-testid="search-withheld">{t("search.text.withheld", { documents: withheld.documents, projects: withheld.projects, level: statusText(t, answer.ceiling) })}</p>}
    {answer.not_reached.length > 0 && <p className="work-note">{t("search.text.notReached", { names: answer.not_reached })}</p>}
    {answer.more.length > 0 && <p className="control-muted">{t("search.text.more", { names: answer.more })}</p>}
  </div>;
}

function PassageRow({ hit, onOpen }: { hit: PassageText; onOpen: () => void }): ReactElement {
  const t = useT();
  return <li><span className="today-item"><button className="link-button work-open" type="button" onClick={onOpen}>{hit.title}</button>
    <small>{hit.project_name} · {hit.place} · {t("knowledge.version.number", { number: hit.version })} · {t(`search.text.by.${hit.by}`)}</small> <Chip value={hit.classification} />
    <span className="search-quote">{hit.text}</span></span></li>;
}

function MemoryRow({ hit, onOpen }: { hit: MemoryText; onOpen: () => void }): ReactElement {
  const t = useT();
  return <li><span className="today-item"><button className="link-button work-open" type="button" onClick={onOpen}>{hit.title}</button>
    <small>{hit.project_name} · {codeText(t, "memory.state", hit.state)} · {t(`search.text.by.${hit.by}`)}{hit.freshness !== "CURRENT" && ` · ${codeText(t, "memory.fresh", hit.freshness)}`}</small> <Chip value={hit.classification} />
    <span className="search-quote">{hit.text}</span></span></li>;
}
