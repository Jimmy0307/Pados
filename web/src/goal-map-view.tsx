// SPDX-License-Identifier: AGPL-3.0-only
// The goals and tasks of a project as an interactive map: select, open, add a subtask, connect two tasks, collapse.
// Every change goes through the goal routes, which check it again (a cycle or another goal is refused there).
import { useMemo, useState, type ReactElement } from "react";
import type { ControlAuth } from "./control-auth";
import { NewTask } from "./goal-task-editor";
import { buildGoalTree, goalLinks } from "./goal-map";
import { useT } from "./i18n";
import { MindMap, textOf, TreeList } from "./map-canvas";
import { requestKey } from "./request-key";
import { Empty, Section } from "./product-ui";
import { allIds, expandedSet, searchNodes, selectNode, selectedNode, toggleNode, withExpanded, type MapMemory, type MapNode } from "./work-map";
import { goalClient, type GoalClient } from "./work-api";
import type { GoalMapData, TaskText } from "./work-types";
import { useAction, WorkFailed } from "./work-ui";
import { StatusLabel } from "./status-label";

type GoalMapViewProps = {
  auth: ControlAuth; onSessionLost?: (error: unknown) => void; project: { id: string; name: string }; data: GoalMapData; memory: MapMemory; onMemory: (memory: MapMemory) => void;
  onOpenGoal: (projectId: string, goalId: string, taskId?: string) => void; onRefresh: () => void;
};

export function GoalMapView({ auth, onSessionLost, project, data, memory, onMemory, onOpenGoal, onRefresh }: GoalMapViewProps): ReactElement {
  const t = useT();
  const action = useAction(onSessionLost);
  const [query, setQuery] = useState("");
  const [linking, setLinking] = useState<MapNode | null>(null);
  const root = useMemo(() => buildGoalTree(project, data), [project, data]);
  const links = useMemo(() => goalLinks(data), [data]);
  const own: MapMemory = { ...memory, ...memory.goals };
  const remember = (next: MapMemory): void => onMemory({ ...next, expanded: memory.expanded, selected: memory.selected, goals: { expanded: next.expanded, selected: next.selected } });
  const openIds = own.expanded[project.id];
  const expanded = useMemo(() => expandedSet({ ...memory, ...memory.goals }, root), [openIds, root]); // eslint-disable-line react-hooks/exhaustive-deps
  const selected = selectedNode(own, root);
  const hits = useMemo(() => new Set(searchNodes(root, query)), [root, query]);
  const change = (node: MapNode, work: (client: GoalClient) => Promise<unknown>): Promise<boolean> =>
    action.run(async () => { await work(goalClient(auth, project.id, node.refs.goalId ?? "")); onRefresh(); });
  const select = (id: string): void => {
    const target = root.id === id ? root : selectedNode(selectNode(own, root, id), root);
    const needed = target?.refs.taskId;
    if (linking && needed && needed !== linking.refs.taskId) {
      setLinking(null);
      void change(linking, (client) => client.addDependency(linking.refs.taskId ?? "", needed));
      return;
    }
    remember(selectNode(own, root, id));
  };
  // The arrow keys only walk to the needed task; Enter chooses it, as a click does.
  const walk = (id: string): void => remember(selectNode(own, root, id));
  const search = (value: string): void => { setQuery(value); const [first] = searchNodes(root, value); if (first) remember(selectNode(own, root, first)); };
  const open = (node: MapNode): void => { if (linking && node.refs.taskId !== linking.refs.taskId) { select(node.id); return; } if (node.refs.goalId) onOpenGoal(project.id, node.refs.goalId, node.refs.taskId); };
  const tree = { root, expanded, selectedId: selected?.id ?? null, hits, links, onSelect: select, onWalk: walk, onToggle: (id: string) => remember(toggleNode(own, root, id)), onOpen: open };
  return <div className="map-layout">
    <Section title={project.name} testId="goal-map">
      <div className="map-toolbar" role="toolbar" aria-label={t("map.title")}>
        <div className="map-modes">{(["map", "list"] as const).map((mode) => <button key={mode} type="button" className={`control-button${memory.mode === mode ? " product-primary" : ""}`} aria-pressed={memory.mode === mode}
          onClick={() => onMemory({ ...memory, mode })}>{t(mode === "map" ? "map.mode.map" : "map.mode.list")}</button>)}</div>
        <button className="control-button" type="button" onClick={() => remember(withExpanded(own, project.id, allIds(root)))}>{t("map.expandAll")}</button>
        <button className="control-button" type="button" onClick={() => remember(withExpanded(own, project.id, [root.id]))}>{t("map.collapseAll")}</button>
        <button className="control-button" type="button" onClick={onRefresh}>{t("map.refresh")}</button>
        <label className="map-search">{t("map.search")}<input className="control-input" type="search" name="goal-map-search" value={query} onChange={(event) => search(event.target.value)} /></label>
        {query && <small className="control-muted">{hits.size ? t("map.searchHits", { count: hits.size }) : t("map.searchNone")}</small>}
      </div>
      {linking && <p className="work-note" role="status">{t("map.linking", { title: textOf(t, linking.title) })} <button className="control-button" type="button" onClick={() => setLinking(null)}>{t("work.cancel")}</button></p>}
      {Boolean(action.error) && <WorkFailed error={action.error} onRetry={() => { action.clear(); onRefresh(); }} />}
      {data.truncated && <p className="control-muted">{t("map.truncated")}</p>}
      {!root.children.length ? <Empty messageKey="goals.empty" /> : memory.mode === "map" ? <MindMap {...tree} /> : <TreeList {...tree} />}
    </Section>
    <GoalNodePanel auth={auth} projectId={project.id} node={selected} busy={action.busy} onOpen={open} onLink={setLinking}
      onCreate={(node, text, key) => change(node, (client) => client.addTask(text, node.refs.taskId ?? null, key))} />
  </div>;
}

type GoalNodePanelProps = { auth: ControlAuth; projectId: string; node: MapNode | null; busy: boolean; onOpen: (node: MapNode) => void; onLink: (node: MapNode) => void; onCreate: (node: MapNode, text: TaskText, key: string) => Promise<boolean> };

function GoalNodePanel({ auth, projectId, node, busy, onOpen, onLink, onCreate }: GoalNodePanelProps): ReactElement {
  const t = useT();
  const [adding, setAdding] = useState<string | null>(null);
  const [key] = useState(() => requestKey("web-map-task"));
  if (!node || !node.refs.goalId) return <Section title={t("map.details")} testId="goal-map-detail"><p className="control-muted">{t("map.goalHint")}</p></Section>;
  const form = adding === node.id;
  const create = async (text: TaskText): Promise<boolean> => { const done = await onCreate(node, text, key.of([node.id, text])); if (done) { key.settle(); setAdding(null); } return done; };
  return <Section title={t("map.details")} testId="goal-map-detail">
    <h3 className="map-detail-title">{textOf(t, node.title)}</h3>
    <dl className="work-facts"><div><dt>{t("map.status")}</dt><dd>{node.statusText ? textOf(t, node.statusText) : <StatusLabel value={node.status} />}</dd></div>
      {node.blocking && <div><dt>{t("map.blocking")}</dt><dd>{textOf(t, node.blocking)}</dd></div>}
      {node.dependencies.length > 0 && <div><dt>{t("map.dependencies")}</dt><dd>{t("list.names", { names: node.dependencies.map((item) => textOf(t, item)) })}</dd></div>}</dl>
    <div className="product-actions"><button className="control-button product-primary" type="button" onClick={() => onOpen(node)}>{t("map.openItem")}</button>
      <button className="control-button" type="button" disabled={busy} onClick={() => setAdding(node.id)}>{t(node.refs.taskId ? "task.addChild" : "map.addTask")}</button>
      {node.refs.taskId && <button className="control-button" type="button" disabled={busy} onClick={() => onLink(node)}>{t("map.addDependency")}</button>}</div>
    {form && <NewTask auth={auth} projectId={projectId} heading={t(node.refs.taskId ? "task.addChild" : "map.addTask")} busy={busy} onCreate={create} onCancel={() => setAdding(null)} />}
  </Section>;
}
