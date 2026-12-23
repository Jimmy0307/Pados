// SPDX-License-Identifier: AGPL-3.0-only
import { useState, type FormEvent, type ReactElement, type ReactNode } from "react";
import { useDialog } from "./dialog";
import {
  projectsOf,
  type AttentionProjection,
  type Banner,
  type RemoteNodes,
  type RemoteNotification,
  type NotificationKind,
  type RemoteRun,
  type RemoteTaskProjection,
  type WorkMapProjection,
} from "./remote-api";
import { useT, type MessageKey, type Translate } from "./i18n";
import { useFormatDate } from "./i18n/page-locale";
import { RichText } from "./i18n/page-locale";
import { pageHref } from "./page-links";
import { statusText, Tagged } from "./status-label";

export type RemoteView = "map" | "tasks" | "jobs" | "projects" | "attention" | "actions";
/** The details beside the page: the focus goes in, Escape closes it, and Tab may leave it. */
function Drawer({ label, onClose, children }: { label: string; onClose: () => void; children: ReactNode }): ReactElement {
  const box = useDialog<HTMLElement>(onClose, false);
  return <aside ref={box} tabIndex={-1} className="rc-drawer" aria-label={label}>{children}</aside>;
}

/** On the Remote sign-in: a local operator on this computer uses the local console, which needs no access proof. */
export function LocalConsoleHint({ base = import.meta.env.BASE_URL }: { base?: string }): ReactElement {
  const t = useT();
  return <p className="rc-note"><RichText text={t("remote.local.hint")}
    parts={{ link: <a href={pageHref("operator", base)}>{t("remote.local.link")}</a> }} /></p>;
}

/** On the sign-in, when the operator inbox sent you here to accept or reject a verified result. */
export function ActionsSignInHint(): ReactElement {
  const t = useT();
  return <div className="rc-note" role="note"><strong>{t("remote.actionsHint.title")}</strong>
    <ol>
      <li>{t("remote.actionsHint.connect")}</li>
      <li>{t("remote.actionsHint.device")}</li>
    </ol></div>;
}

export const REMOTE_VIEWS: { id: RemoteView; label: MessageKey }[] = [
  { id: "map", label: "remote.view.map" },
  { id: "tasks", label: "remote.view.tasks" },
  { id: "jobs", label: "remote.view.jobs" },
  { id: "projects", label: "remote.view.projects" },
  { id: "attention", label: "remote.view.attention" },
  { id: "actions", label: "remote.view.actions" },
];

function runDetail(run: RemoteRun, t: Translate): string {
  const commit = t("remote.run.commit", { status: run.semantic_commit_status || t("remote.run.commit.none") });
  return `${run.project_id} · ${run.progress_status || t("remote.run.noStatus")} · ${commit}`;
}

function RunRow({ run, onSelect }: { run: RemoteRun; onSelect?: () => void }): ReactElement {
  const t = useT();
  return <li className={`rc-run rc-${run.bucket.toLowerCase()}`}>
    <button className="rc-node-button" type="button" onClick={onSelect}>
      <span className="rc-run-head"><strong>{run.goal || run.run_id}</strong><span className="rc-tag"><Tagged value={run.bucket} /></span></span>
      <small>{runDetail(run, t)}</small>
    </button>
  </li>;
}

function Section({ title, runs }: { title: string; runs: RemoteRun[] }): ReactElement {
  const t = useT();
  return <section className="rc-section" aria-label={title}>
    <h2>{title} <span className="rc-count">{runs.length}</span></h2>
    {runs.length === 0 ? <p className="rc-empty">{t("remote.nothing")}</p> : <ul>{runs.map((r) =>
      <li key={r.run_id} className={`rc-run rc-${r.bucket.toLowerCase()}`}>
        <div className="rc-run-head"><strong>{r.goal || r.run_id}</strong><span className="rc-tag"><Tagged value={r.bucket} /></span></div>
        <small>{runDetail(r, t)}</small>
      </li>)}</ul>}
  </section>;
}

const NOTIFICATION_TEXT: Record<NotificationKind, MessageKey> = {
  APPROVAL_REQUIRED: "remote.notification.approval", JOB_FAILED: "remote.notification.failed",
  JOB_COMPLETED: "remote.notification.completed", UPLOAD_QUARANTINED: "remote.notification.quarantined",
};

export function NotificationList({ items, fresh }: { items: RemoteNotification[]; fresh: ReadonlySet<string> }): ReactElement {
  const t = useT();
  const formatDate = useFormatDate();
  return <section className="rc-section" aria-label={t("remote.notifications")}>
    <h2>{t("remote.notifications")} <span className="rc-count">{items.length}</span></h2>
    {items.length === 0 ? <p className="rc-empty">{t("remote.nothing")}</p> : <ul>{items.map((item) =>
      <li key={item.notification_id} className="rc-run">
        <div className="rc-run-head"><strong>{t(NOTIFICATION_TEXT[item.kind])}</strong>
          {fresh.has(item.notification_id) && <span className="rc-tag">{t("remote.notification.new")}</span>}</div>
        <small>{[item.detail.title || item.subject_id, item.project_id, item.created_at && formatDate(item.created_at)].filter(Boolean).join(" · ")}</small>
      </li>)}</ul>}
    <p className="rc-note">{t("remote.notifications.help")}</p>
  </section>;
}

export function AttentionView({ view, notifications = [], fresh = new Set() }: { view: AttentionProjection; notifications?: RemoteNotification[]; fresh?: ReadonlySet<string> }): ReactElement {
  const t = useT();
  return <div>
    <NotificationList items={notifications} fresh={fresh} />
    <Section title={t("remote.section.attention")} runs={view.needs_attention} />
    <Section title={t("remote.section.running")} runs={view.running} />
    <Section title={t("remote.section.waiting")} runs={view.waiting_approval} />
    <Section title={t("remote.section.failed")} runs={view.failed} />
    <Section title={t("remote.section.completed")} runs={view.completed} />
  </div>;
}

export function ProjectsView({ view }: { view: AttentionProjection }): ReactElement {
  const t = useT();
  const projects = projectsOf(view);
  return <section className="rc-section" aria-label={t("remote.projects")}>
    <h2>{t("remote.projects")}</h2>
    {projects.length === 0 ? <p className="rc-empty">{t("remote.projects.none")}</p> :
      <ul>{projects.map((p) => <li key={p.project_id} className="rc-run"><strong>{p.project_id}</strong>
        <small>{t("remote.projects.counts", { waiting: p.counts.WAITING_APPROVAL, failed: p.counts.FAILED, running: p.counts.RUNNING, completed: p.counts.COMPLETED })}</small></li>)}</ul>}
  </section>;
}

export function JobsView({ view, onControl }: { view: AttentionProjection; onControl?: (run: RemoteRun, action: "pause" | "cancel") => void }): ReactElement {
  const t = useT();
  const runs = [...view.running, ...view.waiting_approval, ...view.failed, ...view.completed];
  return <section className="rc-section" aria-label={t("remote.jobs")}>
    <h2>{t("remote.jobs")}</h2>
    {runs.length === 0 ? <p className="rc-empty">{t("remote.jobs.none")}</p> : <ul>{runs.map((run) => <li key={run.run_id} className="rc-run">
      <RunRow run={run} />
      {run.bucket === "RUNNING" && onControl && <div className="rc-actions">
        <button type="button" onClick={() => onControl(run, "pause")}>{t("remote.jobs.pause")}</button>
        <button type="button" onClick={() => onControl(run, "cancel")}>{t("remote.jobs.cancel")}</button>
      </div>}
    </li>)}</ul>}
  </section>;
}

export function ActionsView({ view, onDecide, onEnroll }: { view: AttentionProjection; onDecide?: (run: RemoteRun, decision: "approve" | "reject") => void; onEnroll?: () => void }): ReactElement {
  const t = useT();
  return <section className="rc-section" aria-label={t("remote.view.actions")}>
    <h2>{t("remote.decisions")}</h2>
    <p className="rc-note">{t("remote.decisions.help")}</p>
    {view.waiting_approval.length === 0 ? <p className="rc-empty">{t("remote.decisions.none")}</p> :
      <ul>{view.waiting_approval.map((run) => <li key={run.run_id} className="rc-run">
        <RunRow run={run} />
        <div className="rc-actions">
          <button type="button" className="rc-approve" disabled={!run.approval_ref} onClick={() => onDecide?.(run, "approve")}>{t("remote.decisions.approve")}</button>
          <button type="button" className="rc-reject" disabled={!run.approval_ref} onClick={() => onDecide?.(run, "reject")}>{t("remote.decisions.reject")}</button>
        </div>
      </li>)}</ul>}
    {onEnroll && <button type="button" className="rc-enroll" onClick={onEnroll}>{t("remote.decisions.register")}</button>}
  </section>;
}

export function NodesView({ nodes }: { nodes?: RemoteNodes }): ReactElement {
  const t = useT();
  return <section className="rc-section" aria-label={t("remote.nodes")}>
    <h2>{t("remote.nodes")}</h2>
    {!nodes || nodes.nodes.length === 0 ? <p className="rc-empty">{nodes?.status || t("remote.nodes.none")}</p> :
      <ul>{nodes.nodes.map((n) => <li key={n.node_id} className="rc-run"><strong>{n.node_name || n.node_id}</strong>
        <small><Tagged value={n.state} />{n.stale ? ` · ${t("remote.nodes.stale")}` : ""}{n.authorized ? "" : ` · ${t("remote.nodes.unauthorized")}`}</small></li>)}</ul>}
    <p className="rc-note">{t("remote.nodes.help")}</p>
  </section>;
}

export function ConnectivityBanner({ banner, lastSync }: { banner: Banner; lastSync?: string }): ReactElement {
  const t = useT();
  return <div className={`rc-banner rc-banner-${banner.kind}`} role="region" aria-label={t("remote.banner.label")}>
    <strong>{banner.text}</strong>
    {banner.kind !== "online" && lastSync && <small>{t("remote.banner.lastSync", { time: lastSync })}</small>}
  </div>;
}

export function WorkMapView({
  projection,
  selectedId,
  onSelect,
  nodes,
}: {
  projection: WorkMapProjection;
  selectedId: string | null;
  onSelect: (id: string | null) => void;
  nodes?: RemoteNodes;
}): ReactElement {
  const t = useT();
  const [zoom, setZoom] = useState(100);
  const [collapsed, setCollapsed] = useState<Set<string>>(() => new Set());
  const selectedTask = projection.tasks.find((task) => task.task_id === selectedId);
  const selectedGoal = projection.tasks.flatMap((task) => task.goals.map((goal) => ({ task, goal })))
    .find(({ goal }) => goal.goal_id === selectedId);
  const selectedRun = projection.runs.find((run) => run.run_id === selectedId);

  return <div className="rc-workspace">
    <section className="rc-section rc-map-section" aria-label={t("remote.map.label")}>
      <div className="rc-section-heading"><div><p className="rc-eyebrow">{t("remote.map.eyebrow")}</p><h2>{t("remote.map.title")}</h2></div>
        <div className="rc-map-tools" aria-label={t("remote.map.controls")}>
          <span className="rc-projection">{t("remote.map.authority")}</span>
          <button type="button" aria-label={t("remote.map.zoomOut")} disabled={zoom <= 70} onClick={() => setZoom((value) => Math.max(70, value - 10))}>−</button>
          <span className="rc-zoom-level" aria-live="polite">{zoom}%</span>
          <button type="button" aria-label={t("remote.map.zoomIn")} disabled={zoom >= 130} onClick={() => setZoom((value) => Math.min(130, value + 10))}>+</button>
          <button type="button" onClick={() => setZoom(100)}>{t("remote.map.reset")}</button>
        </div></div>
      <div className="rc-map-canvas" aria-label={t("remote.map.topology")} tabIndex={0}>
        {projection.tasks.length === 0 && <p className="rc-empty">{t("remote.map.empty")}</p>}
        {projection.tasks.map((task) => <article className="rc-map-task" key={task.task_id} style={{ transform: `scale(${zoom / 100})`, transformOrigin: "top left" }}>
          <button className={`rc-map-origin ${selectedId === task.task_id ? "is-selected" : ""}`} type="button" onClick={() => onSelect(task.task_id)}>
            <span className="rc-node-kicker">{t("remote.map.original")}</span><strong>{task.original_intent}</strong>
            <small>{task.project_id} · {task.priority} · <Tagged value={task.work_request_status} /></small>
          </button>
          <div className="rc-map-task-controls">
            <span>{t(task.goals.length === 1 ? "remote.map.goals.one" : "remote.map.goals.many", { count: task.goals.length })}</span>
            <button type="button" aria-expanded={!collapsed.has(task.task_id)} onClick={() => setCollapsed((current) => {
              const next = new Set(current);
              if (next.has(task.task_id)) next.delete(task.task_id); else next.add(task.task_id);
              return next;
            })}>{collapsed.has(task.task_id) ? t("remote.map.expand") : t("remote.map.collapse")}</button>
          </div>
          {!collapsed.has(task.task_id) && <div className="rc-goal-track" aria-label={t("remote.map.goals")}>
            {task.goals.map((goal) => <div className="rc-goal-branch" key={goal.goal_id}>
              <span className="rc-connector" aria-hidden="true" />
              <button className={`rc-map-goal ${selectedId === goal.goal_id ? "is-selected" : ""}`} type="button" onClick={() => onSelect(goal.goal_id)}>
                <span className="rc-node-kicker">{t("remote.map.goal", { state: statusText(t, goal.state) })}</span><strong>{goal.title}</strong>
                <small>{goal.required_capabilities.length ? goal.required_capabilities.join(" · ") : t("remote.map.noCapability")}</small>
              </button>
              <div className="rc-worker-node"><span className="rc-worker-dot" />{task.assignments[0] ? `${task.assignments[0].worker_id} · ${task.assignments[0].reason ?? ""}` : t("remote.map.notAssigned")}</div>
            </div>)}
          </div>}
          {!collapsed.has(task.task_id) && <button className="rc-lineage-link" type="button" onClick={() => onSelect(task.task_id)}>{t("remote.map.openDetails")}</button>}
        </article>)}
      </div>
      {projection.runs.length > 0 && <section className="rc-live-runs" aria-label={t("remote.map.loops")}>
        <h3>{t("remote.map.loops")}</h3><p className="rc-note">{t("remote.map.loops.help")}</p>
        <ul>{projection.runs.map((run) => <li key={run.run_id}><RunRow run={run} onSelect={() => onSelect(run.run_id)} /></li>)}</ul>
      </section>}
      <NodesView nodes={nodes} />
    </section>
    {(selectedTask || selectedGoal || selectedRun) && <Drawer label={t("remote.detail.label")} onClose={() => onSelect(null)}>
      <div className="rc-drawer-head"><div><p className="rc-eyebrow">{t("remote.detail.eyebrow")}</p><h2>{selectedGoal?.goal.title || selectedTask?.original_intent || selectedRun?.goal || selectedRun?.run_id}</h2></div>
        <button type="button" className="rc-close" aria-label={t("remote.detail.close")} onClick={() => onSelect(null)}>×</button></div>
      <dl>
        {selectedTask?.home_goal_status && <><dt>{t("remote.detail.homeGoal")}</dt><dd>{selectedTask.home_goal_status === "DRAFT" ? t("remote.detail.homeGoal.draft") : <Tagged value={selectedTask.home_goal_status} />}</dd></>}
        <dt>{t("remote.detail.status")}</dt><dd>{(selectedGoal || selectedTask || selectedRun) ? <Tagged value={selectedGoal?.goal.state || selectedTask?.work_request_status || selectedRun?.bucket} /> : t("remote.detail.unavailable")}</dd>
        <dt>{t("remote.detail.worker")}</dt><dd>{selectedTask?.assignments[0]?.worker_id || t("remote.detail.worker.none")}</dd>
        <dt>{t("remote.detail.capability")}</dt><dd>{selectedGoal?.goal.required_capabilities.join(", ") || t("remote.detail.capability.none")}</dd>
        <dt>{t("remote.detail.why")}</dt><dd>{t("remote.detail.why.none")}</dd>
        <dt>{t("remote.detail.dependencies")}</dt><dd>{selectedGoal?.goal.dependencies.join(", ") || t("remote.detail.noneRecorded")}</dd>
        <dt>{t("remote.detail.artifacts")}</dt><dd>{selectedTask?.artifacts.map((item) => item.artifact_id).join(", ") || selectedRun?.artifacts?.map((item) => item.ref).join(", ") || t("remote.detail.noneRecorded")}</dd>
        <dt>{t("remote.detail.evidence")}</dt><dd>{selectedTask?.evidence.length || selectedTask?.receipts.length ? t("remote.detail.evidence.yes") : t("remote.detail.evidence.none")}</dd>
        <dt>{t("remote.detail.remaining")}</dt><dd>{selectedTask?.goals.filter((goal) => goal.state !== "COMPLETE").map((goal) => goal.title).join(", ") || t("remote.detail.remaining.none")}</dd>
        <dt>{t("remote.detail.scope")}</dt><dd>{selectedTask?.scope_version_ref || t("remote.detail.scope.none")}</dd>
      </dl>
    </Drawer>}
  </div>;
}

export function TaskAssignmentView({
  tasks,
  projects,
  onCreate,
}: {
  tasks: RemoteTaskProjection[];
  projects: string[];
  onCreate: (project: string, intent: string, priority: "LOW" | "NORMAL" | "HIGH", deadline?: string) => Promise<boolean>;
}): ReactElement {
  const t = useT();
  const [project, setProject] = useState("");
  const [intent, setIntent] = useState("");
  const [priority, setPriority] = useState<"LOW" | "NORMAL" | "HIGH">("NORMAL");
  const [deadline, setDeadline] = useState("");
  const [submitting, setSubmitting] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    if (submitting) return;
    setSubmitting(true);
    try {
      const deadlineIso = deadline ? new Date(deadline).toISOString() : undefined;
      const accepted = await onCreate(project.trim(), intent, priority, deadlineIso);
      if (accepted) {
        setIntent("");
        setDeadline("");
      }
    } finally {
      setSubmitting(false);
    }
  }

  return <section className="rc-section rc-task-page" aria-label={t("remote.view.tasks")}>
    <header className="rc-task-heading"><div><p className="rc-eyebrow">{t("remote.tasks.eyebrow")}</p><h2>{t("remote.tasks.title")}</h2>
      <p className="rc-note">{t("remote.tasks.help")}</p></div></header>
    <form className="rc-task-form" aria-label={t("remote.tasks.form")} onSubmit={(event) => void submit(event)}>
      <label>{t("remote.tasks.intent")}<textarea aria-label={t("remote.tasks.intent")} maxLength={2000} value={intent} onChange={(event) => setIntent(event.target.value)} required /></label>
      <label>{t("remote.tasks.project")}<select aria-label={t("remote.tasks.project")} value={project} onChange={(event) => setProject(event.target.value)} required>
        <option value="" disabled>{t("remote.tasks.chooseProject")}</option>{projects.map((projectId) => <option key={projectId} value={projectId}>{projectId}</option>)}
      </select></label>
      {projects.length === 0 && <p className="rc-note">{t("remote.tasks.noProjects")}</p>}
      <div className="rc-form-row">
        <label>{t("remote.tasks.priority")}<select aria-label={t("remote.tasks.priority")} value={priority} onChange={(event) => setPriority(event.target.value as typeof priority)}>
          <option value="LOW">{t("remote.tasks.priority.LOW")}</option><option value="NORMAL">{t("remote.tasks.priority.NORMAL")}</option><option value="HIGH">{t("remote.tasks.priority.HIGH")}</option>
        </select></label>
        <label>{t("remote.tasks.deadline")} <span className="rc-optional">{t("remote.tasks.optional")}</span><input aria-label={t("remote.tasks.deadline")} type="datetime-local" value={deadline} onChange={(event) => setDeadline(event.target.value)} /></label>
      </div>
      <button type="submit" disabled={submitting || projects.length === 0}>{submitting ? t("remote.tasks.sending") : t("remote.tasks.submit")}</button>
      <p className="rc-note">{t("remote.tasks.intentOnly")}</p>
    </form>
    <div className="rc-task-list"><h2>{t("remote.tasks.recent")} <span className="rc-count">{tasks.length}</span></h2>
      {tasks.length === 0 ? <p className="rc-empty">{t("remote.tasks.none")}</p> : <ul>{tasks.map((task) => <li className="rc-run" key={task.task_id}>
        <div className="rc-run-head"><strong>{task.original_intent}</strong><span className="rc-tag"><Tagged value={task.work_request_status} /></span></div>
        <small>{task.project_id} · {task.priority} · {t(task.goals.length === 1 ? "remote.map.goals.one" : "remote.map.goals.many", { count: task.goals.length })}</small>
      </li>)}</ul>}
    </div>
  </section>;
}
