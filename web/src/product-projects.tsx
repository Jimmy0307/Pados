// SPDX-License-Identifier: AGPL-3.0-only
// 專案 Projects: the list, 建立專案 (a name and a description only: the server derives the folder inside the approved
// workspace), and a project's page: goals and tasks, execution history, ResultCandidates and their decisions, Markdown
// documents (新增 Markdown with a preview, edit with optimistic concurrency), knowledge and the audit events. Every
// read and write is a /control route, sent with this browser's paired session or the control token.
import { useState, type FormEvent, type ReactElement } from "react";
import { formatDate, shortId } from "./api";
import { hasControlAuth, type ControlAuth } from "./control-auth";
import { FileViewer } from "./file-viewer";
import { textFile } from "./files";
import { isSessionLost } from "./identity";
import { useT } from "./i18n";
import {
  contextSummary, createProject, listAllProjects, listDocuments, projectMessages, projectWork, readDocument, writeDocument,
  type DocumentReceipt, type DocumentReconciliation, type ProjectWork,
} from "./product-api";
import type { OpenItem } from "./item-links";
import { localDay } from "./planning";
import { todayView } from "./planning-api";
import { ProjectGoals } from "./project-progress";
import { isArchived, ProjectTools } from "./project-tools";
import { ProgressBar } from "./today-projects";
import { RequestKeys, candidateState } from "./product-flow";
import { useLoad } from "./product-load";
import { Blocked, Chip, Completed, Disabled, Empty, Failed, Loading, MarkdownPreview, Section } from "./product-ui";
import { CapabilityLabel, EventName, ServerText, statusText } from "./status-label";

type Access = { auth: ControlAuth; onSessionLost?: (error: unknown) => void };
type Navigation = { selected: string | null; document: string | null; onDocument: (path: string | null) => void; onOpenGoal: OpenItem; onGoals: (projectId: string) => void; onSelect: (projectId: string | null) => void; onOpenWork: (projectId: string, loopId?: string) => void; onOpenRequest: (projectId: string, requestId: string) => void };

export function ProjectsPage({ auth, onSessionLost, selected, onSelect, ...open }: Access & Navigation): ReactElement {
  const t = useT();
  if (!hasControlAuth(auth)) return <Disabled reason={t("auth.required")} />;
  if (selected) return <ProjectDetail auth={auth} onSessionLost={onSessionLost} projectId={selected} onBack={() => onSelect(null)} {...open} />;
  return <ProjectList auth={auth} onSessionLost={onSessionLost} onSelect={onSelect} />;
}

function ProjectList({ auth, onSessionLost, onSelect }: Access & { onSelect: (projectId: string) => void }): ReactElement {
  const t = useT();
  const projects = useLoad(() => listAllProjects(auth), [auth], onSessionLost);
  const today = useLoad(() => todayView(auth, localDay()), [auth], onSessionLost);
  const progress = new Map((today.data?.portfolio ?? []).map((row) => [row.id, row]));
  const [showArchived, setShowArchived] = useState(false);
  const every = projects.data?.projects ?? [];
  const archived = every.filter(isArchived).length;
  const shown = showArchived ? every : every.filter((project) => !isArchived(project));
  return <>
    <div className="control-heading"><div><span className="control-eyebrow">PADOS</span><h1>{t("projects.title")}</h1><p>{t("projects.detail")}</p></div></div>
    <Section title={t("projects.title")} testId="project-list">
      {projects.loading && <Loading />}
      {Boolean(projects.error) && <Failed error={projects.error} onRetry={projects.reload} />}
      {projects.data && shown.length === 0 && <Empty messageKey="projects.empty" />}
      {shown.length > 0 && <div className="control-table-wrap" tabIndex={0}><table className="control-table product-table">
        <thead><tr><th>{t("projects.name")}</th><th>{t("projects.status")}</th><th>{t("project.progress")}</th><th>{t("projects.updated")}</th><th /></tr></thead>
        <tbody>{shown.map((project) => { const row = progress.get(project.id); return <tr key={project.id}>
          <td><button className="link-button work-open" type="button" onClick={() => onSelect(project.id)}>{project.name}</button></td><td><Chip value={project.status} /></td><td>{row ? <ProgressBar name={project.name} done={row.tasks_done} total={row.tasks_total} /> : "—"}</td><td>{formatDate(project.updated_at)}</td>
          <td><button className="control-button" type="button" onClick={() => onSelect(project.id)} aria-label={`${t("projects.open")} ${project.name}`}>{t("projects.open")}</button></td>
        </tr>; })}</tbody></table></div>}
      {archived > 0 && <label className="work-check"><input type="checkbox" name="show-archived" checked={showArchived} onChange={(event) => setShowArchived(event.target.checked)} />{t("tools.showArchived", { count: archived })}</label>}
    </Section>
    <CreateProject auth={auth} onSessionLost={onSessionLost} onCreated={(id) => { projects.reload(); onSelect(id); }} />
  </>;
}

function CreateProject({ auth, onSessionLost, onCreated }: Access & { onCreated: (projectId: string) => void }): ReactElement {
  const t = useT();
  const [keys] = useState(() => new RequestKeys("web-project"));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  async function submit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError(null);
    try {
      const name = String(form.get("name") || ""), description = String(form.get("description") || "");
      const created = await createProject(auth, name, description, keys.for(name, description));
      keys.done();
      onCreated(created.project.id);
    } catch (failure) {
      setError(failure);
      if (isSessionLost(failure)) onSessionLost?.(failure);
    } finally {
      setBusy(false);
    }
  }
  return <Section title={t("projects.create.title")} testId="create-project">
    <p className="control-muted">{t("projects.create.help")}</p>
    <form className="control-form" aria-label={t("projects.create.title")} onSubmit={(event) => void submit(event)}>
      <label>{t("projects.name")}<input className="control-input" name="name" required maxLength={120} /></label>
      <label>{t("projects.description")}<textarea className="control-input" name="description" rows={3} maxLength={2000} /></label>
      <button className="control-button product-primary" type="submit" disabled={busy}>{busy ? t("state.loading") : t("projects.create")}</button>
    </form>
    {Boolean(error) && <Failed error={error} />}
  </Section>;
}

function ProjectDetail({ auth, onSessionLost, projectId, onBack, onOpenWork, onOpenRequest, onOpenGoal, onGoals, document, onDocument }: Access & Omit<Navigation, "selected" | "onSelect"> & { projectId: string; onBack: () => void }): ReactElement {
  const t = useT();
  const work = useLoad(() => projectWork(auth, projectId), [auth, projectId], onSessionLost);
  const project = work.data?.project;
  return <>
    <button className="control-back product-back" type="button" onClick={onBack}>{t("projects.back")}</button>
    <div className="control-heading"><div><span className="control-eyebrow">{t("projects.title")}</span>
      <h1 data-testid="project-name">{project?.name || shortId(projectId)}</h1>
      <p>{project?.description || " "}</p>
      {project?.folder && <p className="control-muted">{t("projects.folder")}: <code>{project.folder}</code></p>}</div>
      <button className="control-button product-primary" type="button" onClick={() => onOpenWork(projectId)}>{t("projects.ask")}</button></div>
    {work.loading && !work.data && <Loading />}
    {Boolean(work.error) && <Failed error={work.error} onRetry={work.reload} />}
    <ProjectGoals auth={auth} onSessionLost={onSessionLost} projectId={projectId} onOpenGoal={onOpenGoal} onGoals={() => onGoals(projectId)} />
    {work.data && <WorkSummary work={work.data} onOpenRun={(loopId) => onOpenWork(projectId, loopId)} onOpenRequest={(requestId) => onOpenRequest(projectId, requestId)} />}
    <Documents auth={auth} onSessionLost={onSessionLost} projectId={projectId} viewing={document} onViewing={onDocument} onSaved={work.reload} />
    {project && <ProjectTools auth={auth} onSessionLost={onSessionLost} project={project} onChanged={work.reload} />}
    {work.data && <Knowledge auth={auth} projectId={projectId} work={work.data} />}
  </>;
}

function WorkSummary({ work, onOpenRun, onOpenRequest }: { work: ProjectWork; onOpenRequest: (requestId: string) => void; onOpenRun: (loopId: string) => void }): ReactElement {
  const t = useT();
  const stepsByGoal = new Map(work.plans.map((plan) => [plan.task_goal_id, plan]));
  return <div className="product-grid">
    <Section title={t("project.goals")} testId="project-goals">
      {work.goals.length === 0 ? <Empty messageKey="project.goals.empty" /> : work.goals.map((goal) => {
        const plan = stepsByGoal.get(goal.id);
        return <div className="control-row product-row" key={goal.id}><div><button className="link-button work-open" type="button" onClick={() => onOpenRequest(goal.request_id)}>{goal.objective}</button>
          {plan?.steps.map((step) => <small key={step.sequence}>{step.sequence}. {step.title} · <CapabilityLabel id={step.required_capability} />{step.command_id && <> · <code>{step.command_id}</code></>} · {t("work.plan.risk")} {statusText(t, step.risk_level)} · <Chip value={step.status} /></small>)}</div>
          <Chip value={goal.status} /></div>;
      })}
    </Section>
    <Section title={t("requests.title")} testId="project-requests">
      {work.work_requests.length === 0 ? <Empty messageKey="requests.empty" /> : work.work_requests.map((request) => <div className="control-row product-row" key={request.id}>
        <div><strong>{request.title}</strong><small>{formatDate(request.created_at)}</small></div>
        <button className="control-button" type="button" onClick={() => onOpenRequest(request.id)}>{t("request.open")}</button></div>)}
    </Section>
    <Section title={t("project.history")} testId="project-history">
      {work.loops.length === 0 ? <Empty messageKey="project.history.empty" /> : work.loops.map((loop) => <div className="control-row product-row" key={loop.id}>
        <div><strong>{t("project.run", { id: shortId(loop.id) })}</strong><small>{formatDate(loop.created_at)} · {t("work.run.progress", { current: loop.current_iteration ?? 0, max: loop.max_iterations ?? 0 })}</small></div>
        <Chip value={loop.status} /><button className="control-button" type="button" onClick={() => onOpenRun(loop.id)}>{t("project.openRun")}</button></div>)}
    </Section>
    <Section title={t("project.candidates")} testId="project-candidates">
      {work.candidates.length === 0 ? <Empty messageKey="project.candidates.empty" /> : work.candidates.map((candidate) => {
        const state = candidateState(candidate);
        return <div className="control-row product-row" key={candidate.candidate_id}>
          <div><strong>{shortId(candidate.candidate_id || "")}</strong><small>{t("project.candidate.facts", { verification: statusText(t, candidate.verification_status), approval: candidate.approval_status ? statusText(t, candidate.approval_status) : "—", decision: candidate.decision ? statusText(t, candidate.decision) : "—" })}</small></div>
          <Chip value={state === "WAITING_STEP_UP" ? "WAITING_STEP_UP" : state} /></div>;
      })}
    </Section>
  </div>;
}

function Knowledge({ auth, projectId, work }: { auth: ControlAuth; projectId: string; work: ProjectWork }): ReactElement {
  const t = useT();
  const memory = useLoad(() => contextSummary(auth, projectId), [auth, projectId]);
  const messages = useLoad(() => projectMessages(auth, projectId), [auth, projectId]);
  const counts = memory.data?.context.memory_counts || [];
  return <div className="product-grid">
    <Section title={t("project.knowledge")} testId="project-knowledge">
      {counts.length === 0 ? <Empty messageKey="project.knowledge.empty" /> : counts.map((row) => <div className="control-row" key={`${row.verification_status}-${row.freshness_status}`}>
        <span>{statusText(t, row.verification_status)} · {statusText(t, row.freshness_status)}</span><strong>{row.count}</strong></div>)}
      <p className="control-muted">{t("project.messages", { count: messages.data?.messages.length ?? 0 })}</p>
    </Section>
    <Section title={t("project.audit")} testId="project-audit">
      {work.events.length === 0 ? <Empty messageKey="project.audit.empty" /> : <ul className="product-log">{work.events.slice(0, 20).map((event) =>
        <li key={event.sequence_number}><EventName value={event.event_type} /> <small>{formatDate(event.event_time)}</small></li>)}</ul>}
    </Section>
  </div>;
}

function Reconciliation({ status }: { status: DocumentReconciliation }): ReactElement | null {
  const t = useT();
  if (status.state === "CLEAN") return null;
  const problems = [...status.failed, ...status.unaudited];
  return <Blocked message={t(status.state === "PENDING" ? "docs.reconcile.pending" : "docs.reconcile.attention", { count: String(status.pending) })}>
    {problems.length > 0 && <ul className="product-doc-list" data-testid="document-reconciliation">{problems.map((item) =>
      <li key={`${item.code}:${item.path}`}><code>{item.path}</code> <small><ServerText value={item.code} /></small></li>)}</ul>}
  </Blocked>;
}

function Documents({ auth, onSessionLost, projectId, viewing, onViewing, onSaved }: Access & { projectId: string; viewing: string | null; onViewing: (path: string | null) => void; onSaved: () => void }): ReactElement {
  const t = useT();
  const docs = useLoad(() => listDocuments(auth, projectId), [auth, projectId], onSessionLost);
  const [editing, setEditing] = useState<{ path: string; content: string; sha: string | null } | null>(null);
  const [loadError, setLoadError] = useState<unknown>(null);
  const [lastSaved, setLastSaved] = useState<DocumentReceipt | null>(null);
  async function edit(path: string): Promise<void> {
    setLoadError(null);
    setLastSaved(null);
    try {
      const { document } = await readDocument(auth, projectId, path);
      setEditing({ path: document.path, content: document.content, sha: document.sha256 });
    } catch (error) {
      setLoadError(error);
    }
  }
  const writable = docs.data?.writable ?? false;
  return <Section title={t("docs.title")} testId="project-documents">
    {docs.loading && !docs.data && <Loading />}
    {Boolean(docs.error) && <Failed error={docs.error} onRetry={docs.reload} />}
    {docs.data && docs.data.documents.length === 0 && <Empty messageKey="docs.empty" />}
    {docs.data && docs.data.documents.length > 0 && <ul className="product-doc-list">{docs.data.documents.map((doc) => <li key={doc.path}>
      <code>{doc.path}</code> <small>{doc.size} B · SHA-256 {(doc.sha256 || "—").slice(0, 12)}</small>
      <button className="control-button" type="button" onClick={() => onViewing(doc.path)} aria-label={t("viewer.openNamed", { name: doc.path })}>{t("viewer.open")}</button>
      {writable && <button className="control-button" type="button" onClick={() => void edit(doc.path)} aria-label={`${t("docs.edit")} ${doc.path}`}>{t("docs.edit")}</button>}
    </li>)}</ul>}
    {viewing && <FileViewer title={viewing} onClose={() => onViewing(null)}
      load={() => readDocument(auth, projectId, viewing).then(({ document }) => textFile(document.path, document.content, document.sha256 ?? ""))} />}
    {docs.data?.reconciliation && <Reconciliation status={docs.data.reconciliation} />}
    {Boolean(loadError) && <Failed error={loadError} />}
    {docs.data && !writable && <Blocked message={t("docs.readOnly")} />}
    {docs.data && writable && <DocumentEditor key={editing ? `${editing.path}:${editing.sha}` : "new"} auth={auth} onSessionLost={onSessionLost} projectId={projectId}
      initial={editing} onSaved={(receipt) => { setLastSaved(receipt); setEditing(null); docs.reload(); onSaved(); }} />}
    {lastSaved && <Completed message={t("docs.saved", { path: lastSaved.path, sha: lastSaved.sha256.slice(0, 12) })} />}
  </Section>;
}

function DocumentEditor({ auth, onSessionLost, projectId, initial, onSaved }: Access & { projectId: string; initial: { path: string; content: string; sha: string | null } | null; onSaved: (receipt: DocumentReceipt) => void }): ReactElement {
  const t = useT();
  const [path, setPath] = useState(initial?.path || "guide.md");
  const [content, setContent] = useState(initial?.content || t("docs.starter"));
  const [keys] = useState(() => new RequestKeys("web-doc"));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  async function save(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const { document } = await writeDocument(auth, projectId, { path, content, replace: Boolean(initial), expectedSha256: initial?.sha }, keys.for(path, content));
      keys.done();
      onSaved(document);
    } catch (failure) {
      setError(failure);
      if (isSessionLost(failure)) onSessionLost?.(failure);
    } finally {
      setBusy(false);
    }
  }
  return <form className="product-editor" aria-label={initial ? `${t("docs.edit")} ${initial.path}` : t("docs.add")} onSubmit={(event) => void save(event)}>
    <h3>{initial ? `${t("docs.edit")} ${initial.path}` : t("docs.add")}</h3>
    <label>{t("docs.path")}<input className="control-input" name="document-path" value={path} readOnly={Boolean(initial)} maxLength={200} onChange={(event) => setPath(event.target.value)} /></label>
    <div className="product-editor-panes">
      <label>{t("docs.content")}<textarea className="control-input product-editor-text" name="document-content" rows={12} value={content} onChange={(event) => setContent(event.target.value)} /></label>
      <div><span className="control-muted">{t("docs.preview")}</span><MarkdownPreview source={content} /><small className="control-muted">{t("docs.brokenHint")}</small></div>
    </div>
    <button className="control-button product-primary" type="submit" disabled={busy || !path.trim()}>{busy ? t("state.loading") : t("docs.save")}</button>
    {Boolean(error) && <Failed error={error} />}
  </form>;
}
