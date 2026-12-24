// SPDX-License-Identifier: AGPL-3.0-only
// 工作心智圖 (Work Map) page: a mind map (SVG edges + positioned buttons) or a list of the tree that work-map.ts builds
// from GET /control/projects/{id}/work-map. Read-only: selecting, expanding and switching views change page memory only;
// creating work from a node opens the existing work request flow (工作需求 → 執行), which goes through the governed
// work-request and approval routes; a ResultCandidate decision links to the Remote console's WebAuthn step-up.
import { useMemo, useState, type ReactElement } from "react";
import { formatDate } from "./api";
import { ArtifactButton } from "./artifact-button";
import { hasControlAuth, type ControlAuth } from "./control-auth";
import { GoalMapView } from "./goal-map-view";
import { useT, type MessageKey } from "./i18n";
import { MindMap, TreeList, textOf } from "./map-canvas";
import { pageHref } from "./page-links";
import { listProjects, workMap } from "./product-api";
import { useLoad } from "./product-load";
import { goalMap } from "./work-api";
import { Chip, Disabled, Empty, Failed, Loading, Section } from "./product-ui";
import {
  allIds, buildWorkTree, expandedSet, searchNodes, selectNode, selectedNode, toggleNode, withExpanded, type MapMemory, type MapNode, type NextTarget, type WorkMapData,
} from "./work-map";
import { StatusLabel } from "./status-label";

export { textOf };
export type OpenWork = (projectId: string, loopId?: string, draft?: { title: string; text: string }) => void;
export type NodeLinks = { onOpenWork: OpenWork; onOpenRequest: (projectId: string, requestId: string) => void; onOpenApproval: (approvalId: string) => void };
type Props = { auth: ControlAuth; onSessionLost?: (error: unknown) => void; memory: MapMemory; onMemory: (memory: MapMemory) => void; onOpenGoal: (projectId: string, goalId: string, taskId?: string) => void } & NodeLinks;

export function WorkMapPage({ auth, onSessionLost, memory, onMemory, onOpenGoal, ...links }: Props): ReactElement {
  const t = useT();
  const allowed = hasControlAuth(auth);
  const projects = useLoad(allowed ? () => listProjects(auth) : null, [auth, allowed], onSessionLost);
  const list = projects.data?.projects || [];
  const projectId = memory.projectId && list.some((p) => p.id === memory.projectId) ? memory.projectId : list[0]?.id || null;
  const work = useLoad(allowed && projectId ? () => workMap(auth, projectId) : null, [auth, allowed, projectId], onSessionLost);
  const goalLoad = useLoad(allowed && projectId ? () => goalMap(auth, projectId) : null, [auth, allowed, projectId], onSessionLost);
  // While another project loads, the hook still holds the previous one's goals.
  const goals = { ...goalLoad, data: goalLoad.data?.project_id === projectId ? goalLoad.data : null };
  if (!allowed) return <Disabled reason={t("auth.required")} />;
  const project = list.find((p) => p.id === projectId);
  // Until the person chooses, a project with goals opens on its goals, and one without on its records.
  const view = memory.view ?? (goals.data?.goals.length ? "goals" : "records");
  const settled = Boolean(memory.view || goals.data || goals.error);
  return <>
    <div className="control-heading"><div><span className="control-eyebrow">PADOS</span><h1>{t("map.title")}</h1><p>{t("map.detail")}</p></div></div>
    <p className="control-muted map-authority">{t("map.authority")}</p>
    {projects.loading && !projects.data && <Loading />}
    {Boolean(projects.error) && <Failed error={projects.error} onRetry={projects.reload} />}
    {projects.data && list.length === 0 && <Disabled reason={t("map.noProjects")} />}
    {list.length > 0 && <label className="map-project">{t("map.project")}
      <select className="control-input" name="map-project" value={projectId || ""} onChange={(e) => onMemory({ ...memory, projectId: e.target.value })}>
        {list.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>}
    {settled && list.length > 0 && <div className="map-modes" role="group" aria-label={t("map.view")}>{(["goals", "records"] as const).map((item) => <button key={item} type="button" className={`control-button${view === item ? " product-primary" : ""}`}
      aria-pressed={view === item} onClick={() => onMemory({ ...memory, view: item })}>{t(`map.view.${item}`)}</button>)}</div>}
    {view === "goals" && Boolean(goals.error) && <Failed error={goals.error} onRetry={goals.reload} />}
    {view === "goals" && project && goals.data && <GoalMapView key={project.id} auth={auth} onSessionLost={onSessionLost} project={project} data={goals.data} memory={memory} onMemory={onMemory} onOpenGoal={onOpenGoal} onRefresh={goals.reload} />}
    {(work.loading && !work.data || !settled) && <Loading />}
    {view === "records" && Boolean(work.error) && <Failed error={work.error} onRetry={work.reload} />}
    {settled && view === "records" && work.data && work.data.project.id === projectId && <WorkMapView auth={auth} data={work.data} memory={memory} onMemory={onMemory} {...links} onRefresh={work.reload} />}
  </>;
}

export function WorkMapView({ auth, data, memory, onMemory, onRefresh, ...links }: NodeLinks & {
  auth: ControlAuth; data: WorkMapData; memory: MapMemory; onMemory: (memory: MapMemory) => void; onRefresh?: () => void;
}): ReactElement {
  const t = useT();
  const root = useMemo(() => buildWorkTree(data), [data]);
  const [query, setQuery] = useState("");
  const expanded = expandedSet(memory, root);
  const selected = selectedNode(memory, root);
  const hits = searchNodes(root, query);
  const select = (id: string | null) => onMemory(selectNode(memory, root, id));
  const toggle = (id: string) => onMemory(toggleNode(memory, root, id));
  function search(value: string): void {
    setQuery(value);
    const found = searchNodes(root, value);
    if (found.length) select(found[0]);
  }
  return <div className="map-layout">
    <Section title={data.project.name} testId="work-map">
      <div className="map-toolbar" role="toolbar" aria-label={t("map.title")}>
        <div className="map-modes">
          {(["map", "list"] as const).map((mode) => <button key={mode} type="button" className={`control-button${memory.mode === mode ? " product-primary" : ""}`}
            aria-pressed={memory.mode === mode} onClick={() => onMemory({ ...memory, mode })}>{t(mode === "map" ? "map.mode.map" : "map.mode.list")}</button>)}
        </div>
        <button className="control-button" type="button" onClick={() => onMemory(withExpanded(memory, root.refs.projectId, allIds(root)))}>{t("map.expandAll")}</button>
        <button className="control-button" type="button" onClick={() => onMemory(withExpanded(memory, root.refs.projectId, [root.id]))}>{t("map.collapseAll")}</button>
        {onRefresh && <button className="control-button" type="button" onClick={onRefresh}>{t("map.refresh")}</button>}
        <label className="map-search">{t("map.search")}<input className="control-input" type="search" name="map-search" value={query} onChange={(e) => search(e.target.value)} /></label>
        {query && <small className="control-muted" data-testid="map-search-result">{hits.length ? t("map.searchHits", { count: hits.length }) : t("map.searchNone")}</small>}
      </div>
      {data.execution.truncated && <p className="control-muted">{t("map.truncated")}</p>}
      {root.children.length === 0 && <><Empty messageKey="map.empty" />
        <div className="product-actions"><button className="control-button product-primary" type="button" onClick={() => links.onOpenWork(root.refs.projectId)}>{t("map.createWork")}</button></div></>}
      {root.children.length > 0 && (memory.mode === "map"
        ? <MindMap root={root} expanded={expanded} selectedId={selected?.id || null} hits={new Set(hits)} onSelect={select} onToggle={toggle} />
        : <TreeList root={root} expanded={expanded} selectedId={selected?.id || null} hits={new Set(hits)} onSelect={select} onToggle={toggle} />)}
    </Section>
    <NodeDetail key={selected?.id} auth={auth} node={selected} {...links} />
  </div>;
}

const DATE_FACT = /^map\.fact\.\w+At$/;

function NodeDetail({ auth, node, ...links }: NodeLinks & { auth: ControlAuth; node: MapNode | null }): ReactElement {
  const t = useT();
  if (!node) return <Section title={t("map.details")} testId="work-map-detail"><p className="control-muted">{t("map.selectHint")}</p></Section>;
  const canCreate = node.kind === "project" || node.kind === "goal" || node.kind === "task";
  const draft = node.refs.draftTitle ? { title: node.refs.draftTitle, text: node.refs.draftText || node.refs.draftTitle } : undefined;
  const { projectId, loopId, jobId, artifact } = node.refs;
  return <Section title={t("map.details")} testId="work-map-detail">
    <p className="map-detail-kind"><small className="map-kind">{t(`map.kind.${node.kind}` as MessageKey)}</small></p>
    <h3 className="map-detail-title" data-testid="map-detail-title">{textOf(t, node.title)}</h3>
    <dl className="control-details map-detail">
      <div><dt>{t("map.status")}</dt><dd data-testid="map-detail-status"><Chip value={node.status} /></dd></div>
      <div><dt>{t("map.blocking")}</dt><dd data-testid="map-detail-blocking">{node.blocking ? textOf(t, node.blocking) : t("map.none")}</dd></div>
      <div><dt>{t("map.next")}</dt><dd data-testid="map-detail-next">{node.next ? textOf(t, node.next) : t("map.none")}{node.nextTo && <> <NextLink to={node.nextTo} projectId={projectId} draft={draft} {...links} /></>}</dd></div>
      <div><dt>{t("map.dependencies")}</dt><dd>{node.dependencies.length ? <ul className="map-plain">{node.dependencies.map((d, i) => <li key={i}>{textOf(t, d)}</li>)}</ul> : t("map.none")}</dd></div>
      <div><dt>{t("map.history")}</dt><dd data-testid="map-detail-history">{node.history.length
        ? <ul className="map-plain">{node.history.map((h, i) => <li key={i}>{textOf(t, h.title)} · <StatusLabel value={h.status} /> <small>{formatDate(h.at || undefined)}</small></li>)}</ul> : t("map.none")}</dd></div>
      {node.facts.map((fact) => <div key={fact.term}><dt>{t(fact.term)}</dt><dd>{DATE_FACT.test(fact.term) ? formatDate(fact.value === "—" ? undefined : fact.value) : <code className="map-fact">{fact.value}</code>}</dd></div>)}
    </dl>
    <div className="product-actions">
      {canCreate && <button className="control-button product-primary" type="button" onClick={() => links.onOpenWork(projectId, undefined, draft)}>{t("map.createWork")}</button>}
      {jobId && artifact && <ArtifactButton auth={auth} jobId={jobId} artifact={artifact} />}
      {loopId && <button className="control-button" type="button" onClick={() => links.onOpenWork(projectId, loopId)}>{t("map.openRun")}</button>}
    </div>
  </Section>;
}

const NEXT_LABEL = { approval: "map.approve", request: "map.request", run: "map.follow", new: "map.createWork", remote: "map.openDecision" } as const;
type NextLinkProps = NodeLinks & { to: NextTarget; projectId: string; draft?: { title: string; text: string } };

/** The place where the advice beside it can be followed. The page only opens it: nothing is approved or started here. */
function NextLink({ to, projectId, draft, onOpenWork, onOpenRequest, onOpenApproval }: NextLinkProps): ReactElement {
  const t = useT();
  if (to.open === "remote") return <a className="control-button" href={pageHref("remote", import.meta.env.BASE_URL, { view: "actions" })}>{t("map.openDecision")}</a>;
  const open = (): void => {
    if (to.open === "approval") onOpenApproval(to.id);
    else if (to.open === "request") onOpenRequest(projectId, to.id);
    else if (to.open === "run") onOpenWork(projectId, to.id);
    else onOpenWork(projectId, undefined, draft);
  };
  return <button className="control-button" type="button" data-testid="map-next-open" onClick={open}>{t(NEXT_LABEL[to.open])}</button>;
}
