// SPDX-License-Identifier: AGPL-3.0-only
// 記憶 (Memory): what PADOS keeps about one project, in which state, from which source, and what a person may do with it.
import { useState, type ReactElement } from "react";
import { hasControlAuth } from "./control-auth";
import { useT } from "./i18n";
import { useFormatDate } from "./i18n/page-locale";
import { checkSources, listMemories, PAGE_SIZE, proposeResult, resultsWithoutMemory, type CheckResult, type MemoryFilter, type MemoryItem, type MemoryState } from "./memory-api";
import { MemoryPanel } from "./memory-detail";
import { MemorySearchState } from "./memory-meaning";
import { DecisionForm, NoteForm, type Replacing } from "./memory-forms";
import { listProjects } from "./product-api";
import { useLoad } from "./product-load";
import { Completed, Disabled, Empty, Loading, Section } from "./product-ui";
import { codeText, PageTitle, ProjectSelect, useAction, WorkFailed, type Access } from "./work-ui";

const STATES: readonly MemoryState[] = ["CANDIDATE", "HUMAN_CONFIRMED", "PROMOTED", "CONFLICT_CANDIDATE", "SUPERSEDED", "REJECTED", "LEGACY_UNKNOWN"];
const FRESHNESS = ["CURRENT", "STALE", "EXPIRED", "UNKNOWN"] as const;
const NO_FILTER: MemoryFilter = { q: "", state: "", freshness: "", offset: 0 };

export type ProjectPageProps = Access & { selected: string | null; onSelect: (projectId: string) => void };

export function MemoryPage({ auth, onSessionLost, selected, onSelect }: ProjectPageProps): ReactElement {
  const t = useT();
  const allowed = hasControlAuth(auth);
  const projects = useLoad(allowed ? () => listProjects(auth) : null, [auth, allowed], onSessionLost);
  if (!allowed) return <Disabled reason={t("auth.required")} />;
  const list = projects.data?.projects ?? [];
  const projectId = list.find((project) => project.id === selected)?.id ?? list[0]?.id ?? null;
  return <>
    <PageTitle title="memory.title" detail="memory.detail" />
    {projects.loading && !projects.data && <Loading />}
    {Boolean(projects.error) && <WorkFailed error={projects.error} onRetry={projects.reload} />}
    {projects.data && !list.length && <Disabled reason={t("map.noProjects")} />}
    {projectId && <><ProjectSelect projects={list} value={projectId} onChange={onSelect} />
      <ProjectMemory key={projectId} auth={auth} onSessionLost={onSessionLost} projectId={projectId} /></>}
  </>;
}

function ProjectMemory({ auth, onSessionLost, projectId }: Access & { projectId: string }): ReactElement {
  const [filter, setFilter] = useState<MemoryFilter>(NO_FILTER);
  const [open, setOpen] = useState<string | null>(null);
  const [replacing, setReplacing] = useState<Replacing | null>(null);
  const found = useLoad(() => listMemories(auth, projectId, filter), [auth, projectId, filter], onSessionLost);
  const access = { auth, onSessionLost, projectId };
  return <>
    <MissingResults {...access} onProposed={(memoryId) => { setOpen(memoryId); found.reload(); }} />
    <div className="work-columns">
      <MemoryResults {...access} found={found} filter={filter} onFilter={setFilter} open={open} onOpen={setOpen} />
      <div className="memory-side">
        {open && <MemoryPanel key={open} {...access} memoryId={open} onChanged={found.reload} onClose={() => setOpen(null)} onReplace={setReplacing} />}
        <NoteForm key={replacing?.id ?? "new"} {...access} replacing={replacing} onStop={() => setReplacing(null)} onSaved={(memoryId) => { setOpen(memoryId); found.reload(); }} />
        <DecisionForm {...access} onSaved={found.reload} />
      </div>
    </div>
  </>;
}

type ResultsProps = Access & { projectId: string; found: ReturnType<typeof useLoad<Awaited<ReturnType<typeof listMemories>>>>; filter: MemoryFilter; onFilter: (filter: MemoryFilter) => void; open: string | null; onOpen: (memoryId: string) => void };

function MemoryResults({ auth, onSessionLost, projectId, found, filter, onFilter, open, onOpen }: ResultsProps): ReactElement {
  const t = useT();
  const action = useAction(onSessionLost);
  const [words, setWords] = useState(filter.q);
  const [checked, setChecked] = useState<CheckResult | null>(null);
  const page = found.data;
  const change = (part: Partial<MemoryFilter>): void => onFilter({ ...filter, offset: 0, ...part });
  return <Section title={t("memory.list", { count: page?.total ?? 0 })} testId="memory-list">
    <form className="ops-filters" onSubmit={(event) => { event.preventDefault(); change({ q: words.trim() }); }}>
      <label>{t("memory.search")}<input className="control-input" type="search" name="memory-search" maxLength={500} placeholder={t("memory.search.placeholder")} value={words} onChange={(event) => setWords(event.target.value)} /></label>
      <label>{t("memory.filter.state")}<select className="control-input" name="memory-state" value={filter.state} onChange={(event) => change({ state: event.target.value })}>
        <option value="">{t("memory.filter.all")}</option>{STATES.map((state) => <option key={state} value={state}>{t(`memory.state.${state}`)} ({page?.counts[state] ?? 0})</option>)}</select></label>
      <label>{t("memory.filter.freshness")}<select className="control-input" name="memory-freshness" value={filter.freshness} onChange={(event) => change({ freshness: event.target.value })}>
        <option value="">{t("memory.filter.all")}</option>{FRESHNESS.map((item) => <option key={item} value={item}>{t(`memory.fresh.${item}`)}</option>)}</select></label>
    </form>
    <div className="product-actions"><button className="control-button" type="button" onClick={() => change({ q: words.trim() })}>{t("memory.search")}</button>
      <button className="control-button" type="button" disabled={action.busy} onClick={() => { void action.run(async () => { setChecked((await checkSources(auth, projectId)).check); found.reload(); }); }}>{t("memory.check")}</button></div>
    {Boolean(action.error) && <WorkFailed error={action.error} />}
    {page?.search && <MemorySearchState auth={auth} onSessionLost={onSessionLost} projectId={projectId} search={page.search} onIndexed={found.reload} />}
    {checked && <Completed message={t("memory.check.done", checked)} />}
    {found.loading && !page && <Loading />}
    {Boolean(found.error) && <WorkFailed error={found.error} onRetry={found.reload} />}
    {page && !page.memories.length && <Empty messageKey="memory.empty" />}
    {page?.memories.map((memory) => <MemoryRow key={memory.id} memory={memory} open={open === memory.id} onOpen={onOpen} />)}
    {page && page.total > PAGE_SIZE && <div className="product-actions">
      <button className="control-button" type="button" disabled={!filter.offset} onClick={() => change({ offset: Math.max(0, filter.offset - PAGE_SIZE) })}>{t("memory.previous")}</button>
      <button className="control-button" type="button" disabled={filter.offset + PAGE_SIZE >= page.total} onClick={() => change({ offset: filter.offset + PAGE_SIZE })}>{t("memory.next")}</button></div>}
  </Section>;
}

function MemoryRow({ memory, open, onOpen }: { memory: MemoryItem; open: boolean; onOpen: (memoryId: string) => void }): ReactElement {
  const t = useT();
  const date = useFormatDate();
  const tone = memory.used_by_workers ? "done" : memory.freshness === "STALE" ? "failed" : memory.state === "CANDIDATE" ? "blocked" : "none";
  return <article className="work-item" data-testid="memory" data-state={memory.state} aria-current={open}>
    <h3><button className="link-button work-open" type="button" onClick={() => onOpen(memory.id)}>{memory.title}</button></h3>
    <p><span className={`work-chip work-chip-${tone}`}>{codeText(t, "memory.state", memory.state)}</span> {memory.freshness !== "CURRENT" && <span className="work-chip work-chip-failed">{codeText(t, "memory.fresh", memory.freshness)}</span>}</p>
    <p className="memory-text">{memory.text}{memory.truncated && "…"}</p>
    <small className="control-muted">{codeText(t, "memory.origin", memory.origin.type)} · {date(memory.created_at)}</small>
  </article>;
}

function MissingResults({ auth, onSessionLost, projectId, onProposed }: Access & { projectId: string; onProposed: (memoryId: string) => void }): ReactElement | null {
  const t = useT();
  const action = useAction(onSessionLost);
  const missing = useLoad(() => resultsWithoutMemory(auth, projectId), [auth, projectId], onSessionLost);
  if (missing.error) return <WorkFailed error={missing.error} onRetry={missing.reload} />;
  if (!missing.data?.results.length) return null;
  return <Section title={t("memory.results")} testId="memory-missing"><p>{t("memory.results.hint")}</p>
    {Boolean(action.error) && <WorkFailed error={action.error} />}
    {missing.data.results.map((result) => <div className="control-row" key={result.candidate_id}><span>{result.title}</span>
      <button className="control-button" type="button" disabled={action.busy} onClick={() => { void action.run(async () => { const made = await proposeResult(auth, projectId, result.candidate_id); missing.reload(); onProposed(made.memory_id); }); }}>{t("memory.results.again")}</button></div>)}
  </Section>;
}
