// SPDX-License-Identifier: AGPL-3.0-only
import { useResource } from "./useResource";
import { EnterprisePanel } from "./enterprise-panel";
import { ComputeNodesPanel } from "./compute-nodes-panel";
import { useContext, useEffect, useMemo, useState, type ReactElement } from "react";
import { ApprovalsPage, WorkRequestPage } from "./control-actions";
import type { ControlAuth } from "./control-auth";
import { ControlAccessPanel, IdentityPage, IdentityStatus, useIdentity } from "./identity-panel";
import { openedBySsoReturn } from "./sso-panel";
import { inboxAction } from "./page-links";
import { LocaleContext, useT } from "./i18n";
import { useFormatDate } from "./i18n/page-locale";
import { KnowledgePage } from "./knowledge-page";
import { ProjectsPage as ProductProjectsPage } from "./product-projects";
import { WorkPage } from "./product-work";
import { IntegrationsPage } from "./integrations-page";
import { OperationsPage } from "./operations-page";
import { ChatPage } from "./chat-page";
import { ModelsPage } from "./models-page";
import { ProvidersPage } from "./providers-page";
import { UsagePage } from "./usage-page";
import { ResourcesPage } from "./resources-page";
import { EMPTY_MEMORY, type MapMemory } from "./work-map";
import { WorkMapPage } from "./work-map-page";
import { ControlNav } from "./control-nav";
import { BoardPage } from "./board-page";
import { DecisionsPage } from "./decisions-page";
import { GoalsPage, NO_GOAL, type GoalTarget } from "./goals-page";
import { MonitorPage } from "./monitor-page";
import { CONTROL_PAGES, type Page } from "./navigation";
import { RecoveryPage } from "./recovery-page";
import { SearchPage } from "./search-page";
import { SettingsPage } from "./settings-page";
import { TimelinePage } from "./timeline-page";
import { TodayPage } from "./today-page";
import {
  apiFailureText,
  getJson,
  queryString,
  shortId,
  type ApiStatus,
  type ControlActivity,
  type ControlDatabaseOverview,
  type ControlHealth,
  type ControlMemory,
  type ControlTableRows,
  type DecisionInbox,
  type MissionControl,
  type Project,
} from "./api";

function useJson<T>(path: string): { data: T | null; loading: boolean; error: string | null } {
  const resource = useResource<T>(path, () => getJson<T>(path));
  const t = useT();
  return { ...resource, error: resource.error ? apiFailureText(resource.error, t) : null };
}

function StatusTag({ status }: { status?: string | null }): ReactElement {
  const normalized = (status || "UNKNOWN").toUpperCase() as ApiStatus;
  return <span className={`control-status control-status-${normalized.toLowerCase()}`}>{normalized}</span>;
}

const BAD_WHEN_TRUE: ReadonlySet<string> = new Set(["degraded", "blocked"]);

/** An event is something that happened; most have no status, and that is not an unknown one. */
function ActivityStatus({ status }: { status?: string | null }): ReactElement {
  return status && status.toUpperCase() !== "UNKNOWN" ? <StatusTag status={status} /> : <span className="control-muted">—</span>;
}

function StatePanel({ loading, error, empty }: { loading: boolean; error: string | null; empty?: string }): ReactElement {
  const t = useT();
  if (loading) return <div className="control-state">{t("ctl.loading")}</div>;
  if (error) return <div className="control-state control-error"><strong>{t("ctl.unavailable")}</strong><span>{error}</span></div>;
  return <div className="control-state">{empty ?? t("ctl.noRecords")}</div>;
}

function DashboardPage(): ReactElement {
  const t = useT();
  const formatDate = useFormatDate();
  const health = useJson<ControlHealth>("/api/health");
  const overview = useJson<ControlDatabaseOverview>("/api/database/overview");
  const events = useJson<{ events: ControlActivity[] }>("/api/events?page_size=5");
  if (health.loading || overview.loading) return <StatePanel loading={true} error={null} />;
  if (health.error || overview.error || !health.data || !overview.data) return <StatePanel loading={false} error={health.error || overview.error || t("dash.unavailable")} />;
  return <>
    <div className="control-heading"><div><span className="control-eyebrow">{t("dash.eyebrow")}</span><h1>{t("dash.title")}</h1><p>{t("dash.detail")}</p></div><button className="control-button" onClick={() => window.location.reload()}>{t("ctl.refresh")}</button></div>
    <div className="control-metrics"><Metric label={t("dash.runtime")} value={<StatusTag status={health.data.status} />} /><Metric label={t("dash.database")} value={health.data.database.name} /><Metric label={t("dash.projects")} value={health.data.metrics.projects} /><Metric label={t("dash.memory")} value={health.data.metrics.memories} /></div>
    <div className="control-grid"><section className="control-card"><h2>{t("dash.readiness")}</h2>{health.data.checks.map((check) => <div className="control-row" key={check.name}><span>{check.name}</span><StatusTag status={check.status} /></div>)}</section><section className="control-card"><h2>{t("dash.dataMap")}</h2>{overview.data.data_map.map((item) => <div className="control-row" key={item.entity}><strong>{item.entity}</strong><span>{item.tables.join(" · ")}</span></div>)}</section><section className="control-card"><h2>{t("dash.activity")}</h2>{events.data?.events.length ? events.data.events.map((event) => <div className="control-row" key={`${event.source}-${event.id}`}><ActivityStatus status={event.status} /><span>{event.name} · {formatDate(event.timestamp)}</span></div>)
      : events.data ? <p className="control-muted">{t("dash.activity.none")}</p> : <StatePanel loading={events.loading} error={events.error} />}</section></div>
  </>;
}

function MissionControlPage(): ReactElement {
  const t = useT();
  const result = useJson<MissionControl>("/api/mission-control");
  if (result.loading || result.error || !result.data) return <StatePanel loading={result.loading} error={result.error} />;
  const health = result.data.system_health;
  return <>
    <Header title={t("mission.title")} detail={t("mission.detail", { count: result.data.projects.length })} />
    <section className="control-card">
      <h2>{t("mission.health", { state: health.state.toUpperCase() })}</h2>
      <div className="control-metrics">
        {(["alive", "configured", "usable", "ready", "degraded", "blocked"] as const).map((key) => <Metric key={key} label={t(`mission.health.${key}`)} value={<StatusTag status={health[key] !== BAD_WHEN_TRUE.has(key) ? "OK" : "WARNING"} />} />)}
      </div>
      {health.checks.map((check) => <div className="control-row" key={check.name}><span>{check.name}</span><StatusTag status={check.status} /><small>{check.detail}</small></div>)}
    </section>
    <EnterprisePanel enterprise={result.data.enterprise} />
    <ComputeNodesPanel computeNodes={result.data.compute_nodes} />
    <div className="control-grid">
      {result.data.projects.map((project) => <section className="control-card" key={project.project_id}>
        <div className="control-row"><h2>{project.project.name || shortId(project.project_id)}</h2><StatusTag status={project.project_status} /></div>
        <p className="control-muted">{t("mission.goal")}</p>
        {project.current_goal ? <div className="control-row"><strong>{project.current_goal.objective}</strong><StatusTag status={project.current_goal.status} /></div> : <p className="control-muted">{t("mission.goal.none")}</p>}
        <div className="control-row"><strong>{t("mission.blockers")}</strong><span>{project.blockers.length}</span></div>
        {project.blockers.slice(0, 3).map((item) => <div className="control-row" key={item.id}><span>{item.description}</span><StatusTag status={item.severity} /></div>)}
        <div className="control-row"><strong>{t("mission.decisions")}</strong><span>{project.next_decisions.length}</span></div>
        {project.next_decisions.slice(0, 3).map((item) => <div className="control-row" key={item.id}>{item.question}</div>)}
        <div className="control-row"><strong>{t("mission.runs")}</strong><span>{project.active_runs.length}</span></div>
        {project.active_runs.slice(0, 3).map((item) => <div className="control-row" key={item.id}><span>{item.name || shortId(item.id)}</span><StatusTag status={item.status} /></div>)}
        <div className="control-row"><strong>{t("mission.results")}</strong><span>{project.recent_accepted_results.length}</span></div>
        {project.recent_accepted_results.slice(0, 3).map((item) => <div className="control-row" key={item.id}><span>{item.title || shortId(item.id)}</span><small>{t("mission.scope", { version: item.accepted_scope_version })}</small></div>)}
      </section>)}
    </div>
    {result.data.projects.length === 0 && <StatePanel loading={false} error={null} empty={t("mission.empty")} />}
  </>;
}

function InboxOpenCell({ item, onReview }: { item: DecisionInbox["items"][number]; onReview: (approvalId: string) => void }): ReactElement {
  const t = useT();
  const action = inboxAction(item.open, item.target, import.meta.env.BASE_URL, t);
  if (action.kind === "link") return <><a href={action.href}>{action.label}</a>{action.hint && <small>{action.hint}</small>}</>;
  if (action.kind === "in-console") return <><button className="control-button" type="button" onClick={() => onReview(action.approvalId)}>{action.label}</button>{action.hint && <small>{action.hint}</small>}</>;
  return <><code>{action.path}</code><small>{action.hint}</small></>;
}

function DecisionInboxPage({ onReview }: { onReview: (approvalId: string) => void }): ReactElement {
  const t = useT();
  const result = useJson<DecisionInbox>("/api/decision-inbox");
  if (result.loading || result.error || !result.data) return <StatePanel loading={result.loading} error={result.error} />;
  return <>
    <Header title={t("inbox.title")} detail={t("inbox.detail", { count: result.data.count })} />
    {result.data.items.length === 0 ? <StatePanel loading={false} error={null} empty={t("inbox.empty")} /> : <section className="control-card"><div className="control-table-wrap"><table className="control-table"><thead><tr><th>{t("ctl.col.project")}</th><th>{t("inbox.col.item")}</th><th>{t("inbox.col.type")}</th><th>{t("inbox.col.priority")}</th><th>{t("ctl.col.status")}</th><th>{t("inbox.col.reason")}</th><th>{t("inbox.col.action")}</th><th>{t("inbox.col.target")}</th></tr></thead><tbody>{result.data.items.map((item) => <tr key={item.id}><td>{item.project}</td><td>{item.item}</td><td>{item.type}</td><td>{item.priority}</td><td><StatusTag status={item.status} /></td><td>{item.reason_source}</td><td>{item.required_human_action}</td><td><InboxOpenCell item={item} onReview={onReview} /></td></tr>)}</tbody></table></div></section>}
  </>;
}

function Metric({ label, value }: { label: string; value: ReactElement | string | number }): ReactElement {
  return <div className="control-metric"><span>{label}</span><strong>{value}</strong></div>;
}

function ProjectsPage(): ReactElement {
  const t = useT();
  const formatDate = useFormatDate();
  const [query, setQuery] = useState("");
  const result = useJson<{ projects: Project[]; pagination: { total: number } }>(`/api/projects${queryString({ q: query, page_size: 100 })}`);
  if (result.loading || result.error || !result.data) return <StatePanel loading={result.loading} error={result.error} />;
  return <><Header title={t("registered.title")} detail={t("registered.detail", { count: result.data.pagination.total })} /><section className="control-card"><input className="control-input" aria-label={t("registered.search")} placeholder={t("registered.search")} value={query} onChange={(event) => setQuery(event.target.value)} /><div className="control-table-wrap"><table className="control-table"><thead><tr><th>{t("ctl.col.project")}</th><th>{t("ctl.col.status")}</th><th>{t("registered.col.memory")}</th><th>{t("registered.col.tasks")}</th><th>{t("registered.col.runs")}</th><th>{t("registered.col.updated")}</th></tr></thead><tbody>{result.data.projects.map((project) => <tr key={project.id}><td><strong>{project.name || project.slug || shortId(project.id)}</strong><small>{project.root_path || t("registered.noRoot")}</small></td><td><StatusTag status={project.status} /></td><td>{project.memory_count ?? 0}</td><td>{project.task_count ?? 0}</td><td>{project.run_count ?? 0}</td><td>{formatDate(project.updated_at)}</td></tr>)}</tbody></table></div></section></>;
}

function MemoryPage(): ReactElement {
  const t = useT();
  const [query, setQuery] = useState("");
  const result = useJson<{ memories: ControlMemory[]; pagination: { total: number } }>(`/api/memories${queryString({ q: query, page_size: 25 })}`);
  if (result.loading || result.error || !result.data) return <StatePanel loading={result.loading} error={result.error} />;
  return <><Header title={t("memory.title")} detail={t("memory.detail")} /><section className="control-card"><input className="control-input" aria-label={t("memory.search")} placeholder={t("memory.search.placeholder")} value={query} onChange={(event) => setQuery(event.target.value)} /><div className="control-table-wrap"><table className="control-table"><thead><tr><th>{t("memory.col.memory")}</th><th>{t("memory.col.verification")}</th><th>{t("memory.col.freshness")}</th><th>{t("memory.col.importance")}</th><th>{t("memory.col.source")}</th></tr></thead><tbody>{result.data.memories.map((memory) => <tr key={memory.memory_id}><td><strong>{memory.title}</strong><small>{memory.content_summary}</small></td><td><StatusTag status={memory.verification_status} /></td><td><StatusTag status={memory.freshness_status} /></td><td>{memory.importance}</td><td>{memory.source_type}</td></tr>)}</tbody></table></div></section></>;
}

function DatabasePage(): ReactElement {
  const t = useT();
  const overview = useJson<ControlDatabaseOverview>("/api/database/overview");
  const [table, setTable] = useState("projects");
  const rows = useJson<ControlTableRows>(`/api/database/tables/public/${encodeURIComponent(table)}/rows?page_size=25`);
  if (overview.loading || overview.error || !overview.data) return <StatePanel loading={overview.loading} error={overview.error} />;
  return <><Header title={t("database.title")} detail={t("database.detail")} /><div className="control-database"><section className="control-card"><h2>{t("database.tables")}</h2>{overview.data.tables.map((item) => <button className={`control-table-button ${item.name === table ? "selected" : ""}`} key={item.name} onClick={() => setTable(item.name)}>{item.name}<small>{item.estimated_row_count ?? t("database.view")}</small></button>)}</section><section className="control-card"><h2>{table}</h2>{rows.loading || rows.error || !rows.data ? <StatePanel loading={rows.loading} error={rows.error} /> : <div className="control-table-wrap"><table className="control-table"><thead><tr>{rows.data.table.columns.map((column) => <th key={column.name}>{column.name}</th>)}</tr></thead><tbody>{rows.data.rows.map((row, index) => <tr key={index}>{rows.data?.table.columns.map((column) => <td key={column.name}>{formatCell(row[column.name])}</td>)}</tr>)}</tbody></table></div>}</section></div></>;
}

function ActivityPage(): ReactElement {
  const t = useT();
  const formatDate = useFormatDate();
  const runs = useJson<{ runs: ControlActivity[] }>("/api/runs?page_size=100");
  const events = useJson<{ events: ControlActivity[] }>("/api/events?page_size=100");
  if (runs.loading || events.loading || runs.error || events.error || !runs.data || !events.data) return <StatePanel loading={runs.loading || events.loading} error={runs.error || events.error} />;
  const rows = [...runs.data.runs, ...events.data.events];
  return <><Header title={t("activity.title")} detail={t("activity.detail", { count: rows.length })} /><section className="control-card"><div className="control-table-wrap"><table className="control-table"><thead><tr><th>{t("ctl.col.status")}</th><th>{t("activity.col.name")}</th><th>{t("activity.col.time")}</th><th>{t("activity.col.source")}</th></tr></thead><tbody>{rows.map((row) => <tr key={`${row.source}-${row.id}`}><td><ActivityStatus status={row.status} /></td><td>{row.name}</td><td>{formatDate(row.timestamp)}</td><td>{row.source}</td></tr>)}</tbody></table></div></section></>;
}

function SystemPage(): ReactElement {
  const t = useT();
  const result = useJson<Record<string, unknown>>("/api/system");
  if (result.loading || result.error || !result.data) return <StatePanel loading={result.loading} error={result.error} />;
  return <><Header title={t("system.title")} detail={t("system.detail")} /><section className="control-card"><dl className="control-details">{Object.entries(result.data).map(([key, value]) => <div key={key}><dt>{key.replaceAll("_", " ")}</dt><dd>{formatCell(value)}</dd></div>)}</dl></section></>;
}

function Header({ title, detail }: { title: string; detail: string }): ReactElement {
  const t = useT();
  return <div className="control-heading"><div><span className="control-eyebrow">{t("ctl.eyebrow")}</span><h1>{title}</h1><p>{detail}</p></div></div>;
}

function formatCell(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

type WriteAccess = { auth: ControlAuth; pairingOffered: boolean; onSessionLost: (error: unknown) => void };

function ApprovalsSurface({ access, focus }: { access: WriteAccess; focus: string | null }): ReactElement {
  const t = useT();
  const inbox = useJson<DecisionInbox>("/api/decision-inbox");
  if (inbox.loading || inbox.error || !inbox.data) return <StatePanel loading={inbox.loading} error={inbox.error} />;
  return <><Header title={t("approvals.title")} detail={t("approvals.detail")} /><ApprovalsPage {...access} items={inbox.data.items} focus={focus} /></>;
}

function WorkRequestSurface({ access }: { access: WriteAccess }): ReactElement {
  const t = useT();
  const projects = useJson<{ projects: Project[] }>("/api/projects?page_size=100");
  if (projects.loading || projects.error || !projects.data) return <StatePanel loading={projects.loading} error={projects.error} />;
  return <><Header title={t("newWork.title")} detail={t("newWork.detail")} /><WorkRequestPage {...access} projects={projects.data.projects} /></>;
}

export function ControlCenter({ onBack }: { onBack: () => void }): ReactElement {
  const t = useT();
  const [page, setPage] = useState<Page>(() => (openedBySsoReturn() ? "identity" : "mission"));  // SSO return message
  // The control token is held in this component's memory only (never in browser storage) and only sent to /control.
  const [controlValue, setControlValue] = useState("");
  // This browser's paired session (identity-panel.tsx): restored on every load; its CSRF token also lives in memory only.
  const identity = useIdentity();
  const paired = identity.view.phase === "paired";
  // Once a session exists the typed token is not needed: forget it, so a write never carries both.
  useEffect(() => { if (paired) setControlValue(""); }, [paired]);
  // Keyed on the values, not the view object: a fresh read of the same session must not refetch every panel.
  const csrfToken = paired && identity.view.phase === "paired" ? identity.view.session.csrfToken : "";
  const deviceId = paired && identity.view.phase === "paired" ? identity.view.session.deviceId : "";
  const auth = useMemo<ControlAuth>(() => csrfToken ? { kind: "session", csrfToken, deviceId } : controlValue,
    [csrfToken, deviceId, controlValue]);
  const access: WriteAccess = { auth, pairingOffered: identity.view.phase === "unpaired", onSessionLost: identity.sessionLost };
  const [focus, setFocus] = useState<string | null>(null);
  const review = (approvalId: string) => { setFocus(approvalId); setPage("approvals"); };
  const writes = CONTROL_PAGES.has(page);
  // The locale belongs to the whole page (main.tsx): its switch is in the top bar, shared with the corpus workspace.
  const locale = useContext(LocaleContext);
  const [productProject, setProductProject] = useState<string | null>(null);
  type Draft = { title: string; text: string };
  const [workTarget, setWorkTarget] = useState<{ projectId: string | null; loopId: string | null; draft: Draft | null; nonce: number }>({ projectId: null, loopId: null, draft: null, nonce: 0 });
  const openWork = (projectId: string, loopId?: string, draft?: Draft) => { setWorkTarget((w) => ({ projectId, loopId: loopId || null, draft: draft || null, nonce: w.nonce + 1 })); setPage("workloop"); };
  // 工作心智圖: expanded nodes, the selection and the view mode live in page memory for this session only.
  const [mapMemory, setMapMemory] = useState<MapMemory>(EMPTY_MEMORY);
  const openProject = (projectId: string) => { setProductProject(projectId); setPage("product"); };
  const [goal, setGoal] = useState<GoalTarget>(NO_GOAL);
  const openGoal = (projectId: string, goalId: string, taskId?: string): void => { setGoal({ projectId, goalId, taskId: taskId ?? null }); setPage("goals"); };
  const content = page === "goals" ? <GoalsPage auth={auth} onSessionLost={identity.sessionLost} target={goal} onTarget={setGoal} onOpenRun={openWork} />
    : page === "today" ? <TodayPage auth={auth} onSessionLost={identity.sessionLost} onOpenGoal={openGoal} onOpenRun={openWork} onDecisions={() => setPage("decisions")} />
    : page === "board" ? <BoardPage auth={auth} onSessionLost={identity.sessionLost} selected={productProject} onSelect={setProductProject} onOpenGoal={openGoal} />
    : page === "timeline" ? <TimelinePage auth={auth} onSessionLost={identity.sessionLost} selected={productProject} onSelect={setProductProject} onOpenGoal={openGoal} />
    : page === "search" ? <SearchPage auth={auth} onSessionLost={identity.sessionLost} onOpenGoal={openGoal} onOpenRun={openWork} onOpenProject={openProject} onOpenKnowledge={(projectId) => { setProductProject(projectId); setPage("knowledge"); }} onOpenMemory={() => setPage("memory")} />
    : page === "decisions" ? <DecisionsPage auth={auth} onSessionLost={identity.sessionLost} onOpenGoal={openGoal} onReview={review} onRecovery={() => setPage("recovery")} />
    : page === "monitor" ? <MonitorPage auth={auth} onSessionLost={identity.sessionLost} onOpenRun={openWork} onOpenGoal={openGoal} />
    : page === "recovery" ? <RecoveryPage auth={auth} onSessionLost={identity.sessionLost} onOpenRun={openWork} onOpenGoal={openGoal} onNewRequest={(projectId) => openWork(projectId)} />
    : page === "settings" ? <SettingsPage auth={auth} onSessionLost={identity.sessionLost} onPage={setPage} />
    : page === "product" ? <ProductProjectsPage auth={auth} onSessionLost={identity.sessionLost} selected={productProject} onSelect={setProductProject} onOpenWork={openWork} />
    : page === "knowledge" ? <KnowledgePage auth={auth} onSessionLost={identity.sessionLost} selected={productProject} onSelect={setProductProject} />
    : page === "workloop" ? <WorkPage key={workTarget.nonce} auth={auth} onSessionLost={identity.sessionLost} initialProjectId={workTarget.projectId} resumeLoopId={workTarget.loopId} initialDraft={workTarget.draft} onOpenProject={openProject} />
    : page === "workmap" ? <WorkMapPage auth={auth} onSessionLost={identity.sessionLost} memory={mapMemory} onMemory={setMapMemory} onOpenWork={openWork} onOpenGoal={openGoal} />
    : page === "resources" ? <ResourcesPage auth={auth} onSessionLost={identity.sessionLost} />
    : page === "operations" ? <OperationsPage auth={auth} onSessionLost={identity.sessionLost} />
    : page === "integrations" ? <IntegrationsPage auth={auth} onSessionLost={identity.sessionLost} onOpenModels={() => setPage("providers")} />
    : page === "providers" ? <ProvidersPage auth={auth} onSessionLost={identity.sessionLost} />
    : page === "chat" ? <ChatPage auth={auth} onSessionLost={identity.sessionLost} onOpenWork={openWork} onOpenModels={() => setPage("models")} />
    : page === "models" ? <ModelsPage auth={auth} onSessionLost={identity.sessionLost} />
    : page === "usage" ? <UsagePage auth={auth} onSessionLost={identity.sessionLost} />
    : page === "mission" ? <MissionControlPage /> : page === "inbox" ? <DecisionInboxPage onReview={review} /> : page === "approvals" ? <ApprovalsSurface access={access} focus={focus} /> : page === "work" ? <WorkRequestSurface access={access} /> : page === "identity" ? <><Header title={t("device.title")} detail={t("device.detail")} /><IdentityPage identity={identity} auth={auth} controlValue={controlValue} onControlValue={setControlValue} /></> : page === "dashboard" ? <DashboardPage /> : page === "projects" ? <ProjectsPage /> : page === "memory" ? <MemoryPage /> : page === "database" ? <DatabasePage /> : page === "runs" ? <ActivityPage /> : <SystemPage />;
  return <div className="control-shell"><aside className="control-sidebar"><div className="control-brand"><strong>PADOS</strong><span>{t("nav.brand")}</span></div><ControlNav page={page} onPage={setPage} /><div className="control-identity-side"><IdentityStatus view={identity.view} /></div><button className="control-back" onClick={onBack}>{t("nav.back")}</button><p className="control-muted">{t("nav.note")}</p></aside><main className="control-main" lang={locale}>{writes && <ControlAccessPanel identity={identity} controlValue={controlValue} onControlValue={setControlValue} />}{content}</main></div>;
}
