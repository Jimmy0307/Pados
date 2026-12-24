// SPDX-License-Identifier: AGPL-3.0-only
import { useState, type FormEvent, type ReactElement } from "react";
import {
  type AttentionProjection,
  type Banner,
  type RemoteNotification,
  type NotificationKind,
  type RemoteRun,
  type ProjectNames,
  type RemoteTaskProjection,
} from "./remote-api";
import { useT, type MessageKey } from "./i18n";
import { useFormatDate } from "./i18n/page-locale";
import { RichText } from "./i18n/page-locale";
import { pageHref } from "./page-links";
import { projectName, RunFacts, runStatusText, stageText, taskWords } from "./remote-work";

export type RemoteView = "map" | "tasks" | "jobs" | "projects" | "attention" | "actions";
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
  { id: "jobs", label: "remote.jobs" },
  { id: "projects", label: "remote.projects" },
  { id: "attention", label: "remote.view.attention" },
  { id: "actions", label: "remote.view.actions" },
];

type SectionProps = { title: string; runs: RemoteRun[]; names?: ProjectNames };

function Section({ title, runs, names }: SectionProps): ReactElement {
  const t = useT();
  return <section className="rc-section" aria-label={title}>
    <h2>{title} <span className="rc-count">{runs.length}</span></h2>
    {runs.length === 0 ? <p className="rc-empty">{t("remote.nothing")}</p> : <ul>{runs.map((r) =>
      <li key={r.run_id} className={`rc-run rc-${r.bucket.toLowerCase()}`}><RunFacts run={r} names={names} /></li>)}</ul>}
  </section>;
}

const NOTIFICATION_TEXT: Record<NotificationKind, MessageKey> = {
  APPROVAL_REQUIRED: "remote.notification.approval", JOB_FAILED: "remote.notification.failed", JOB_STOPPED: "remote.notification.stopped",
  JOB_COMPLETED: "remote.notification.completed", UPLOAD_QUARANTINED: "remote.notification.quarantined",
};

export function NotificationList({ items, fresh, names }: { items: RemoteNotification[]; fresh: ReadonlySet<string>; names?: ProjectNames }): ReactElement {
  const t = useT();
  const formatDate = useFormatDate();
  return <section className="rc-section" aria-label={t("remote.notifications")}>
    <h2>{t("remote.notifications")} <span className="rc-count">{items.length}</span></h2>
    {items.length === 0 ? <p className="rc-empty">{t("remote.nothing")}</p> : <ul>{items.map((item) =>
      <li key={item.notification_id} className="rc-run">
        <div className="rc-run-head"><strong>{t(NOTIFICATION_TEXT[item.kind])}</strong>
          {fresh.has(item.notification_id) && <span className="rc-tag">{t("remote.notification.new")}</span>}</div>
        <small>{[item.detail.title, projectName(names, item.project_id, t), item.created_at && formatDate(item.created_at)].filter(Boolean).join(" · ")}</small>
      </li>)}</ul>}
    <p className="rc-note">{t("remote.notifications.help")}</p>
  </section>;
}

export function AttentionView({ view, notifications = [], fresh = new Set() }: { view: AttentionProjection; notifications?: RemoteNotification[]; fresh?: ReadonlySet<string> }): ReactElement {
  const t = useT();
  const names = view.project_names;
  return <div>
    <NotificationList items={notifications} fresh={fresh} names={names} />
    <Section title={t("remote.section.attention")} runs={view.needs_attention} names={names} />
    <Section title={t("remote.section.stopped")} runs={view.stopped ?? []} names={names} />
    <Section title={t("remote.section.running")} runs={view.running} names={names} />
    <Section title={t("remote.section.waiting")} runs={view.waiting_approval} names={names} />
    <Section title={t("remote.section.failed")} runs={view.failed} names={names} />
    <Section title={t("remote.section.completed")} runs={view.completed} names={names} />
  </div>;
}

export function ActionsView({ view, onDecide, onEnroll }: { view: AttentionProjection; onDecide?: (run: RemoteRun, decision: "approve" | "reject") => void; onEnroll?: () => void }): ReactElement {
  const t = useT();
  return <section className="rc-section" aria-label={t("remote.view.actions")}>
    <h2>{t("remote.decisions")}</h2>
    <p className="rc-note">{t("remote.decisions.help")}</p>
    {view.waiting_approval.length === 0 ? <p className="rc-empty">{t("remote.decisions.none")}</p> :
      <ul>{view.waiting_approval.map((run) => <li key={run.run_id} className="rc-run rc-waiting_approval">
        <RunFacts run={run} names={view.project_names} />
        {run.semantic_commit_status && <small>{runStatusText(t, run.semantic_commit_status)}</small>}
        <div className="rc-actions">
          <button type="button" className="rc-approve" disabled={!run.approval_ref} onClick={() => onDecide?.(run, "approve")}>{t("remote.decisions.approve")}</button>
          <button type="button" className="rc-reject" disabled={!run.approval_ref} onClick={() => onDecide?.(run, "reject")}>{t("remote.decisions.reject")}</button>
        </div>
      </li>)}</ul>}
    {onEnroll && <button type="button" className="rc-enroll" onClick={onEnroll}>{t("remote.decisions.register")}</button>}
  </section>;
}

export function ConnectivityBanner({ banner, lastSync }: { banner: Banner; lastSync?: string }): ReactElement {
  const t = useT();
  return <div className={`rc-banner rc-banner-${banner.kind}`} role="region" aria-label={t("remote.banner.label")}>
    <strong>{banner.text}</strong>
    {banner.kind !== "online" && lastSync && <small>{t("remote.banner.lastSync", { time: lastSync })}</small>}
  </div>;
}

export function TaskAssignmentView({
  tasks,
  projects,
  names,
  onCreate,
}: {
  tasks: RemoteTaskProjection[];
  projects: string[];
  names?: ProjectNames;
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
      <label>{t("remote.tasks.intent")}<textarea aria-label={t("remote.tasks.intent")} maxLength={1600} value={intent} onChange={(event) => setIntent(event.target.value)} required /></label>
      <label>{t("remote.tasks.project")}<select aria-label={t("remote.tasks.project")} value={project} onChange={(event) => setProject(event.target.value)} required>
        <option value="" disabled>{t("remote.tasks.chooseProject")}</option>{projects.map((projectId) => <option key={projectId} value={projectId}>{projectName(names, projectId, t)}</option>)}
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
        <div className="rc-run-head"><strong>{taskWords(task, t)}</strong><span className="rc-tag">{stageText(t, task.stage)}</span></div>
        <small>{projectName(names, task.project_id, t)} · {t(`remote.tasks.priority.${task.priority}`)}</small>
      </li>)}</ul>}
    </div>
  </section>;
}
