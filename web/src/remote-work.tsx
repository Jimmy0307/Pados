// SPDX-License-Identifier: AGPL-3.0-only
// The Remote console's work pages: the map of sent tasks, the runs and the projects. Every line here is a value the Home
// Base sent. A value it did not send has no line, so nothing looks as if it had been read when it was not.
import { useContext, useState, type ReactElement, type ReactNode } from "react";
import { useDialog } from "./dialog";
import { hasMessage, LocaleContext, useT, type Translate } from "./i18n";
import { useFormatDate } from "./i18n/page-locale";
import { projectsOf, runsOf, type AttentionProjection, type ProjectNames, type RemoteJob, type RemoteNodes, type RemoteRun, type RemoteTaskProjection, type RunAction, type WorkMapProjection } from "./remote-api";
import { checkedState, CapabilityLabel, statusText, Tagged } from "./status-label";

/** The name of a project; when its level keeps the name at home, the start of its id tells it from the others. */
export function projectName(names: ProjectNames | undefined, id: string, t: Translate): string {
  return names?.[id] === null ? t("remote.project.withheld", { id: id.slice(0, 8) }) : names?.[id] ?? id;
}
export const taskWords = (task: RemoteTaskProjection, t: Translate): string => task.original_intent ?? t("remote.task.withheld");
/** The words of a run, or that the level of its project keeps them at the home computer. */
export const runTitle = (run: RemoteRun, t: Translate): string => run.goal || t("remote.run.withheld");

export function stageText(t: Translate, stage: string): string {
  const key = `remote.stage.${stage}`;
  return hasMessage(key) ? t(key) : statusText(t, stage);
}

/** The state of a run or of a result, in words. */
export function runStatusText(t: Translate, status: string): string {
  const key = `remote.result.${status}`;
  return hasMessage(key) ? t(key) : statusText(t, status);
}

function workerName(t: Translate, type: string): string {
  const key = `remote.worker.${type}`;
  return hasMessage(key) ? t(key) : type;
}

/** What has to happen next, and where; null when nothing waits for a person. */
function nextText(t: Translate, stage: string): string | null {
  const key = `remote.next.${stage}`;
  return hasMessage(key) ? t(key) : null;
}

function Stage({ stage }: { stage: string }): ReactElement {
  const t = useT();
  return <span className="rc-tag" data-code={stage} title={stage}>{stageText(t, stage)}</span>;
}

export function RunFacts({ run, names }: { run: RemoteRun; names?: ProjectNames }): ReactElement {
  const t = useT();
  const date = useFormatDate();
  const at = run.finished_at ? t("remote.run.finished", { at: date(run.finished_at) }) : run.started_at && t("remote.run.started", { at: date(run.started_at) });
  return <><div className="rc-run-head"><strong>{runTitle(run, t)}</strong><span className="rc-tag"><Tagged value={run.bucket} /></span></div>
    <small>{[projectName(names, run.project_id, t), run.status && runStatusText(t, run.status), at].filter(Boolean).join(" · ")}</small></>;
}

/** The details beside the page: the focus goes in, Escape closes it, and Tab may leave it. */
function Drawer({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }): ReactElement {
  const t = useT();
  const box = useDialog<HTMLElement>(onClose, false);
  return <aside ref={box} tabIndex={-1} className="rc-drawer" aria-label={t("remote.detail.label")}>
    <div className="rc-drawer-head"><div><p className="rc-eyebrow">{t("remote.detail.eyebrow")}</p><h2>{title}</h2></div>
      <button type="button" className="rc-close" aria-label={t("remote.detail.close")} onClick={onClose}>×</button></div>
    {children}
  </aside>;
}

/** One fact; nothing at all when the Home Base sent no value for it. */
function Fact({ name, children }: { name: string; children?: ReactNode }): ReactElement | null {
  return children === undefined || children === null || children === "" || children === false ? null : <><dt>{name}</dt><dd>{children}</dd></>;
}

function JobLine({ job }: { job: RemoteJob }): ReactElement {
  const t = useT();
  const date = useFormatDate();
  const at = job.completed_at ?? job.started_at ?? job.queued_at;
  return <><strong>{job.step ?? <CapabilityLabel id={job.capability} />}</strong>
    <small><Tagged value={job.status} /> · {workerName(t, job.worker_type)} ({job.worker_id}){at && ` · ${date(at)}`}{job.error_code && <> · <code>{job.error_code}</code></>}</small></>;
}

function kindLabel(task: RemoteTaskProjection, locale: "en" | "zh-TW"): string | undefined {
  return task.work_kind?.label[locale];
}

function TaskDetail({ task, names }: { task: RemoteTaskProjection; names?: ProjectNames }): ReactElement {
  const t = useT();
  const locale = useContext(LocaleContext);
  const date = useFormatDate();
  return <dl>
    <Fact name={t("remote.detail.status")}><Stage stage={task.stage} /></Fact>
    <Fact name={t("remote.detail.next")}>{nextText(t, task.stage)}</Fact>
    <Fact name={t("remote.tasks.project")}>{projectName(names, task.project_id, t)}</Fact>
    <Fact name={t("remote.detail.kind")}>{kindLabel(task, locale)}</Fact>
    <Fact name={t("remote.tasks.priority")}>{t(`remote.tasks.priority.${task.priority}`)}</Fact>
    <Fact name={t("remote.tasks.deadline")}>{task.deadline && date(task.deadline)}</Fact>
    <Fact name={t("remote.detail.sent")}>{date(task.created_at)}</Fact>
    <Fact name={t("remote.detail.jobs")}>{task.assignments.length > 0 && <ul className="rc-lines">{task.assignments.map((job) => <li key={job.job_id}><JobLine job={job} /></li>)}</ul>}</Fact>
    <Fact name={t("remote.detail.files")}>{task.artifacts.length > 0 && <ul className="rc-lines">{task.artifacts.map((file) => <li key={`${file.name}${file.sha256}`}>{file.name ?? t("remote.detail.fileWithheld")} <small>SHA-256 <code title={file.sha256}>{file.sha256.slice(0, 12)}…</code></small></li>)}</ul>}</Fact>
    <Fact name={t("remote.detail.receipts")}>{task.receipts.length > 0 && <ul className="rc-lines">{task.receipts.map((item) => <li key={item.receipt_id}><code>{item.receipt_id}</code></li>)}</ul>}</Fact>
    <Fact name={t("remote.detail.more")}>{task.more_not_listed && t("remote.detail.more.help")}</Fact>
  </dl>;
}

function RunDetail({ run, names }: { run: RemoteRun; names?: ProjectNames }): ReactElement {
  const t = useT();
  const date = useFormatDate();
  return <dl>
    <Fact name={t("remote.detail.status")}>{run.status && runStatusText(t, run.status)}</Fact>
    <Fact name={t("remote.tasks.project")}>{projectName(names, run.project_id, t)}</Fact>
    <Fact name={t("remote.detail.started")}>{run.started_at && date(run.started_at)}</Fact>
    <Fact name={t("remote.detail.finished")}>{run.finished_at && date(run.finished_at)}</Fact>
    <Fact name={t("remote.detail.commit")}>{run.semantic_commit_status && runStatusText(t, run.semantic_commit_status)}</Fact>
  </dl>;
}

function TaskCard({ task, names, zoom, selected, onSelect }: { task: RemoteTaskProjection; names?: ProjectNames; zoom: number; selected: boolean; onSelect: (id: string) => void }): ReactElement {
  const t = useT();
  const [open, setOpen] = useState(true);
  const { assignments: jobs } = task;
  return <article className="rc-map-task" style={{ transform: `scale(${zoom / 100})`, transformOrigin: "top left" }}>
    <button className={`rc-map-origin ${selected ? "is-selected" : ""}`} type="button" onClick={() => onSelect(task.task_id)}>
      <span className="rc-node-kicker">{t("remote.map.original")}</span><strong>{taskWords(task, t)}</strong>
      <small>{projectName(names, task.project_id, t)} · {t(`remote.tasks.priority.${task.priority}`)} · {stageText(t, task.stage)}</small>
    </button>
    {nextText(t, task.stage) && <p className="rc-note rc-next">{nextText(t, task.stage)}</p>}
    {jobs.length > 0 && <div className="rc-map-task-controls"><span>{t(jobs.length === 1 ? "remote.map.jobs.one" : "remote.map.jobs.many", { count: jobs.length })}</span>
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>{t(open ? "remote.map.collapse" : "remote.map.expand")}</button></div>}
    {open && jobs.length > 0 && <ol className="rc-goal-track" aria-label={t("remote.map.jobs")} tabIndex={0}>{jobs.map((job) => <li className="rc-goal-branch" key={job.job_id}>
      <span className="rc-connector" aria-hidden="true" /><div className="rc-map-goal"><JobLine job={job} /></div></li>)}</ol>}
    <button className="rc-lineage-link" type="button" onClick={() => onSelect(task.task_id)}>{t("remote.map.openDetails")}</button>
  </article>;
}

function nodesText(t: Translate, nodes: RemoteNodes | undefined): string {
  const key = `remote.nodes.status.${nodes?.status ?? ""}`;
  return hasMessage(key) ? t(key) : t("remote.nodes.none");
}

export function NodesView({ nodes }: { nodes?: RemoteNodes }): ReactElement {
  const t = useT();
  return <section className="rc-section" aria-label={t("remote.nodes")}>
    <h2>{t("remote.nodes")}</h2>
    {!nodes || nodes.nodes.length === 0 ? <p className="rc-empty">{nodesText(t, nodes)}</p> :
      <ul>{nodes.nodes.map((n) => <li key={n.node_id} className="rc-run"><strong>{n.node_name || n.node_id}</strong>
        <small><Tagged value={checkedState(n)} />{n.stale ? ` · ${t("remote.nodes.stale")}` : ""}{n.authorized ? "" : ` · ${t("remote.nodes.unauthorized")}`}</small></li>)}</ul>}
    <p className="rc-note">{t("remote.nodes.help")}</p>
  </section>;
}

type WorkMapProps = { projection: WorkMapProjection; selectedId: string | null; onSelect: (id: string | null) => void; nodes?: RemoteNodes };

export function WorkMapView({ projection, selectedId, onSelect, nodes }: WorkMapProps): ReactElement {
  const t = useT();
  const [zoom, setZoom] = useState(100);
  const { tasks, project_names: names } = projection;
  const shown = new Set(tasks.map((task) => task.run_id));
  const others = projection.runs.filter((run) => !shown.has(run.run_id));
  const task = tasks.find((item) => item.task_id === selectedId);
  const run = projection.runs.find((item) => item.run_id === selectedId);
  return <div className="rc-workspace">
    <section className="rc-section rc-map-section" aria-label={t("remote.map.label")}>
      <div className="rc-section-heading"><div><p className="rc-eyebrow">{t("remote.map.eyebrow")}</p><h2>{t("remote.map.title")}</h2></div>
        <div className="rc-map-tools" role="group" aria-label={t("remote.map.controls")}>
          <span className="rc-projection">{t("remote.map.authority")}</span>
          <button type="button" aria-label={t("remote.map.zoomOut")} disabled={zoom <= 70} onClick={() => setZoom((value) => Math.max(70, value - 10))}>−</button>
          <span className="rc-zoom-level" aria-live="polite">{zoom}%</span>
          <button type="button" aria-label={t("remote.map.zoomIn")} disabled={zoom >= 130} onClick={() => setZoom((value) => Math.min(130, value + 10))}>+</button>
          <button type="button" onClick={() => setZoom(100)}>{t("remote.map.reset")}</button>
        </div></div>
      <div className="rc-map-canvas" role="group" aria-label={t("remote.map.topology")} tabIndex={0}>
        {tasks.length === 0 && <p className="rc-empty">{t("remote.map.empty")}</p>}
        {tasks.map((item) => <TaskCard key={item.request_id} task={item} names={names} zoom={zoom} selected={selectedId === item.task_id} onSelect={onSelect} />)}
      </div>
      {others.length > 0 && <section className="rc-live-runs" aria-label={t("remote.map.loops")}>
        <h3>{t("remote.map.loops")}</h3><p className="rc-note">{t("remote.map.loops.help")}</p>
        <ul>{others.map((item) => <li key={item.run_id} className={`rc-run rc-${item.bucket.toLowerCase()}`}>
          <button className="rc-node-button" type="button" onClick={() => onSelect(item.run_id)}><RunFacts run={item} names={names} /></button></li>)}</ul>
      </section>}
      <NodesView nodes={nodes} />
    </section>
    {task ? <Drawer key={task.task_id} title={taskWords(task, t)} onClose={() => onSelect(null)}><TaskDetail task={task} names={names} /></Drawer>
      : run && <Drawer key={run.run_id} title={runTitle(run, t)} onClose={() => onSelect(null)}><RunDetail run={run} names={names} /></Drawer>}
  </div>;
}

type JobsProps = { view: AttentionProjection; onControl?: (run: RemoteRun, action: RunAction) => void; busy?: boolean; offline?: boolean; project?: string; onProject?: (project: string) => void };

/** The buttons are the actions the Home Base said it accepts from this actor; it checks again on every one. */
export function JobsView({ view, onControl, busy = false, offline = false, project = "", onProject }: JobsProps): ReactElement {
  const t = useT();
  const names = view.project_names;
  const all = runsOf(view);
  const ids = [...new Set([...Object.keys(names ?? {}), ...all.map((run) => run.project_id)])];
  const runs = project ? all.filter((run) => run.project_id === project) : all;
  return <section className="rc-section" aria-label={t("remote.jobs")}>
    <h2>{t("remote.jobs")} <span className="rc-count">{runs.length}</span></h2>
    <p className="rc-note">{t("remote.jobs.help")}</p>
    {onProject && ids.length > 1 && <label className="rc-filter">{t("remote.tasks.project")}<select value={project} onChange={(event) => onProject(event.target.value)}>
      <option value="">{t("remote.jobs.allProjects")}</option>{ids.map((id) => <option key={id} value={id}>{projectName(names, id, t)}</option>)}</select></label>}
    {runs.length === 0 ? <p className="rc-empty">{t("remote.jobs.none")}</p> : <ul>{runs.map((run) => <li key={run.run_id} className={`rc-run rc-${run.bucket.toLowerCase()}`} data-run={run.run_id}>
      <RunFacts run={run} names={names} />
      {run.bucket === "STOPPED" && <p className="rc-note">{t(run.status === "PAUSED" ? "remote.jobs.pausedHelp" : "remote.jobs.stoppedHelp")}</p>}
      {onControl && (run.controls ?? []).length > 0 && <div className="rc-actions">{(run.controls ?? []).map((action) =>
        <button key={action} type="button" className={action === "cancel" ? "rc-reject" : undefined} disabled={busy || offline} aria-label={`${t(`remote.jobs.${action}`)}: ${runTitle(run, t)}`} onClick={() => onControl(run, action)}>{t(`remote.jobs.${action}`)}</button>)}</div>}
    </li>)}</ul>}
  </section>;
}

export function ProjectsView({ view, projects, onOpen }: { view: AttentionProjection; projects?: readonly string[]; onOpen?: (project: string) => void }): ReactElement {
  const t = useT();
  const rows = projectsOf(view, projects);
  return <section className="rc-section" aria-label={t("remote.projects")}>
    <h2>{t("remote.projects")} <span className="rc-count">{rows.length}</span></h2>
    {rows.length === 0 ? <p className="rc-empty">{t("remote.projects.none")}</p> :
      <ul>{rows.map(({ project_id: id, counts }) => <li key={id} className="rc-run"><strong>{projectName(view.project_names, id, t)}</strong>
        <small>{t("remote.projects.counts", { waiting: counts.WAITING_APPROVAL, stopped: counts.STOPPED, failed: counts.FAILED, running: counts.RUNNING, completed: counts.COMPLETED, cancelled: counts.CANCELLED })}</small>
        {onOpen && <div className="rc-actions"><button type="button" aria-label={`${t("remote.projects.open")}: ${projectName(view.project_names, id, t)}`} onClick={() => onOpen(id)}>{t("remote.projects.open")}</button></div>}</li>)}</ul>}
  </section>;
}
