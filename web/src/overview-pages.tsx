// SPDX-License-Identifier: AGPL-3.0-only
// The read-only pages of the Control Center (GET /api/* of the local server): overview, inbox, records and system.
import { useState, type ReactElement } from "react";
import {
  queryString, shortId, type ControlActivity, type ControlDatabaseOverview, type ControlHealth, type ControlMemory,
  type ControlTableRows, type DecisionInbox, type MissionControl, type Project,
} from "./api";
import { ComputeNodesPanel } from "./compute-nodes-panel";
import { ApprovalsPage, InboxNeeds, WorkRequestPage } from "./control-actions";
import type { ControlAuth } from "./control-auth";
import { EnterprisePanel } from "./enterprise-panel";
import { hasMessage, useT } from "./i18n";
import { useFormatDate } from "./i18n/page-locale";
import { formatCell, Header, Metric, SearchCard, StatePanel, Table, useJson, useLastData, useSettled } from "./overview-parts";
import { inboxAction } from "./page-links";
import { ServerText, StatusLabel, statusText } from "./status-label";

const BAD_WHEN_TRUE: ReadonlySet<string> = new Set(["degraded", "blocked"]);
const HEALTH_FLAGS = ["alive", "configured", "usable", "ready", "degraded", "blocked"] as const;
const SHOWN_PER_PROJECT = 3;

/** An event is something that happened; most have no status, and that is not an unknown one. */
function ActivityStatus({ status }: { status?: string | null }): ReactElement {
  return status && status.toUpperCase() !== "UNKNOWN" ? <StatusLabel value={status} /> : <span className="control-muted">—</span>;
}

export function DashboardPage(): ReactElement {
  const t = useT();
  const health = useJson<ControlHealth>("/api/health");
  const overview = useJson<ControlDatabaseOverview>("/api/database/overview");
  const events = useJson<{ events: ControlActivity[] }>("/api/events?page_size=5");
  if (health.loading || overview.loading) return <StatePanel loading={true} error={null} />;
  if (health.error || overview.error || !health.data || !overview.data) return <StatePanel loading={false} error={health.error || overview.error || t("dash.unavailable")} />;
  const { status, checks, metrics, database } = health.data;
  return <>
    <div className="control-heading"><div><span className="control-eyebrow">{t("dash.eyebrow")}</span><h1>{t("dash.title")}</h1><p>{t("dash.detail")}</p></div>
      <button className="control-button" type="button" onClick={() => window.location.reload()}>{t("ctl.refresh")}</button></div>
    <div className="control-metrics"><Metric label={t("dash.runtime")} value={<StatusLabel value={status} />} /><Metric label={t("dash.database")} value={database.name} />
      <Metric label={t("dash.projects")} value={metrics.projects} /><Metric label={t("dash.memory")} value={metrics.memories} /></div>
    <div className="control-grid">
      <section className="control-card"><h2>{t("dash.readiness")}</h2>{checks.map((check) => <div className="control-row" key={check.name}><span>{check.name}</span><StatusLabel value={check.status} /></div>)}</section>
      <section className="control-card"><h2>{t("dash.dataMap")}</h2>{overview.data.data_map.map((item) => <div className="control-row" key={item.entity}><strong>{item.entity}</strong><span>{item.tables.join(" · ")}</span></div>)}</section>
      <RecentActivity events={events.data?.events ?? null} loading={events.loading} error={events.error} />
    </div>
  </>;
}

function RecentActivity({ events, loading, error }: { events: ControlActivity[] | null; loading: boolean; error: string | null }): ReactElement {
  const t = useT();
  const formatDate = useFormatDate();
  return <section className="control-card"><h2>{t("dash.activity")}</h2>
    {!events && <StatePanel loading={loading} error={error} />}
    {events?.length === 0 && <p className="control-muted">{t("dash.activity.none")}</p>}
    {events?.map((event) => <div className="control-row" key={`${event.source}-${event.id}`}><ActivityStatus status={event.status} /><span><ServerText value={event.name} /> · {formatDate(event.timestamp)}</span></div>)}
  </section>;
}

export function MissionControlPage(): ReactElement {
  const t = useT();
  const result = useJson<MissionControl>("/api/mission-control");
  if (result.loading || result.error || !result.data) return <StatePanel loading={result.loading} error={result.error} />;
  const { system_health: health, projects, enterprise, compute_nodes: nodes } = result.data;
  return <>
    <Header title={t("mission.title")} detail={t("mission.detail", { count: projects.length })} />
    <section className="control-card">
      <h2 title={health.state.toUpperCase()}>{t("mission.health", { state: statusText(t, health.state) })}</h2>
      <div className="control-metrics">
        {HEALTH_FLAGS.map((key) => <Metric key={key} label={t(`mission.health.${key}`)} value={<StatusLabel value={health[key] !== BAD_WHEN_TRUE.has(key) ? "OK" : "WARNING"} />} />)}
      </div>
      {health.checks.map((check) => <div className="control-row" key={check.name}><span>{check.name}</span><StatusLabel value={check.status} /><small>{check.detail}</small></div>)}
    </section>
    <EnterprisePanel enterprise={enterprise} />
    <ComputeNodesPanel computeNodes={nodes} />
    <div className="control-grid">{projects.map((project) => <MissionProject key={project.project_id} project={project} />)}</div>
    {projects.length === 0 && <StatePanel loading={false} error={null} empty={t("mission.empty")} />}
  </>;
}

function MissionProject({ project }: { project: MissionControl["projects"][number] }): ReactElement {
  const t = useT();
  const { current_goal: goal, blockers, next_decisions: decisions, active_runs: runs, recent_accepted_results: results } = project;
  return <section className="control-card">
    <div className="control-row"><h2>{project.project.name || shortId(project.project_id)}</h2><StatusLabel value={project.project_status} /></div>
    <p className="control-muted">{t("mission.goal")}</p>
    {goal ? <div className="control-row"><strong>{goal.objective}</strong><StatusLabel value={goal.status} /></div> : <p className="control-muted">{t("mission.goal.none")}</p>}
    <div className="control-row"><strong>{t("mission.blockers")}</strong><span>{blockers.length}</span></div>
    {blockers.slice(0, SHOWN_PER_PROJECT).map((item) => <div className="control-row" key={item.id}><span>{item.description}</span><StatusLabel value={item.severity} /></div>)}
    <div className="control-row"><strong>{t("mission.decisions")}</strong><span>{decisions.length}</span></div>
    {decisions.slice(0, SHOWN_PER_PROJECT).map((item) => <div className="control-row" key={item.id}>{item.question}</div>)}
    <div className="control-row"><strong>{t("mission.runs")}</strong><span>{runs.length}</span></div>
    {runs.slice(0, SHOWN_PER_PROJECT).map((item) => <div className="control-row" key={item.id}><span>{item.name ? <ServerText value={item.name} /> : shortId(item.id)}</span><StatusLabel value={item.status} /></div>)}
    <div className="control-row"><strong>{t("mission.results")}</strong><span>{results.length}</span></div>
    {results.slice(0, SHOWN_PER_PROJECT).map((item) => <div className="control-row" key={item.id}><span>{item.title || shortId(item.id)}</span><small>{t("mission.scope", { version: item.accepted_scope_version })}</small></div>)}
  </section>;
}

type OnReview = { onReview: (approvalId: string) => void };

function InboxOpenCell({ item, onReview }: OnReview & { item: DecisionInbox["items"][number] }): ReactElement {
  const t = useT();
  const action = inboxAction(item.open, item.target, import.meta.env.BASE_URL, t);
  const hint = action.hint && <small>{action.hint}</small>;
  if (action.kind === "link") return <><a href={action.href}>{action.label}</a>{hint}</>;
  if (action.kind === "in-console") return <><button className="control-button" type="button" onClick={() => onReview(action.approvalId)}>{action.label}</button>{hint}</>;
  return <><code>{action.path}</code><small>{action.hint}</small></>;
}

export function DecisionInboxPage({ onReview }: OnReview): ReactElement {
  const t = useT();
  const result = useJson<DecisionInbox>("/api/decision-inbox");
  if (result.loading || result.error || !result.data) return <StatePanel loading={result.loading} error={result.error} />;
  const columns = [t("ctl.col.project"), t("inbox.col.item"), t("inbox.col.type"), t("inbox.col.priority"), t("ctl.col.status"), t("inbox.col.reason"), t("inbox.col.action"), t("inbox.col.target")];
  return <>
    <Header title={t("inbox.title")} detail={t("inbox.detail", { count: result.data.count })} />
    {result.data.items.length === 0 ? <StatePanel loading={false} error={null} empty={t("inbox.empty")} />
      : <section className="control-card"><Table label={t("inbox.title")} columns={columns}>{result.data.items.map((item) => <tr key={item.id}>
        <td>{item.project}</td><td>{item.item}</td><td title={item.type}>{statusText(t, item.type)}</td><td>{item.priority}</td><td><StatusLabel value={item.status} /></td>
        <td><ServerText value={item.reason_source} /></td><td><InboxNeeds item={item} /></td><td><InboxOpenCell item={item} onReview={onReview} /></td></tr>)}</Table></section>}
  </>;
}

export function RegisteredProjectsPage(): ReactElement {
  const t = useT();
  const formatDate = useFormatDate();
  const [query, setQuery] = useState("");
  const read = useJson<{ projects: Project[]; pagination: { total: number } }>(`/api/projects${queryString({ q: useSettled(query), page_size: 100 })}`);
  const data = useLastData(read);
  const columns = [t("ctl.col.project"), t("ctl.col.status"), t("registered.col.memory"), t("registered.col.tasks"), t("registered.col.runs"), t("registered.col.updated")];
  return <><Header title={t("registered.title")} detail={t("registered.detail", { count: data?.pagination.total ?? "—" })} />
    <SearchCard label={t("registered.search")} placeholder={t("registered.search")} query={query} onQuery={setQuery} read={read}>
      {!data ? <StatePanel loading={true} error={null} /> : data.projects.length === 0 ? <StatePanel loading={false} error={null} />
        : <Table label={t("registered.title")} columns={columns}>{data.projects.map((project) => <tr key={project.id}>
          <td><strong>{project.name || project.slug || shortId(project.id)}</strong><small>{project.root_path || t("registered.noRoot")}</small></td>
          <td><StatusLabel value={project.status} /></td><td>{project.memory_count ?? 0}</td><td>{project.task_count ?? 0}</td><td>{project.run_count ?? 0}</td><td>{formatDate(project.updated_at)}</td></tr>)}</Table>}
    </SearchCard></>;
}

export function MemoryPage(): ReactElement {
  const t = useT();
  const [query, setQuery] = useState("");
  const read = useJson<{ memories: ControlMemory[]; pagination: { total: number } }>(`/api/memories${queryString({ q: useSettled(query), page_size: 25 })}`);
  const data = useLastData(read);
  const columns = [t("memory.col.memory"), t("memory.col.verification"), t("memory.col.freshness"), t("memory.col.importance"), t("memory.col.source")];
  return <><Header title={t("memory.title")} detail={t("memory.detail")} />
    <SearchCard label={t("memory.search")} placeholder={t("memory.search.placeholder")} query={query} onQuery={setQuery} read={read}>
      {!data ? <StatePanel loading={true} error={null} /> : data.memories.length === 0 ? <StatePanel loading={false} error={null} />
        : <Table label={t("memory.title")} columns={columns}>{data.memories.map((memory) => <tr key={memory.memory_id}>
          <td><strong>{memory.title}</strong><small>{memory.content_summary}</small></td><td><StatusLabel value={memory.verification_status} /></td><td><StatusLabel value={memory.freshness_status} /></td>
          <td>{memory.importance}</td><td><ServerText value={memory.source_type} /></td></tr>)}</Table>}
    </SearchCard></>;
}

export function DatabasePage(): ReactElement {
  const t = useT();
  const overview = useJson<ControlDatabaseOverview>("/api/database/overview");
  const [table, setTable] = useState("projects");
  const rows = useJson<ControlTableRows>(`/api/database/tables/public/${encodeURIComponent(table)}/rows?page_size=25`);
  if (overview.loading || overview.error || !overview.data) return <StatePanel loading={overview.loading} error={overview.error} />;
  const names = rows.data?.table.columns.map((column) => column.name) ?? [];
  return <><Header title={t("database.title")} detail={t("database.detail")} /><div className="control-database">
    <section className="control-card"><h2>{t("database.tables")}</h2>{overview.data.tables.map((item) => <button type="button" className={`control-table-button ${item.name === table ? "selected" : ""}`} aria-pressed={item.name === table} key={item.name}
      onClick={() => setTable(item.name)}>{item.name}<small>{item.estimated_row_count ?? t("database.view")}</small></button>)}</section>
    <section className="control-card"><h2>{table}</h2>{rows.loading || rows.error || !rows.data ? <StatePanel loading={rows.loading} error={rows.error} />
      : <Table label={table} columns={names}>{rows.data.rows.map((row, index) => <tr key={index}>{names.map((name) => <td key={name}>{formatCell(row[name])}</td>)}</tr>)}</Table>}</section></div></>;
}

export function ActivityPage(): ReactElement {
  const t = useT();
  const formatDate = useFormatDate();
  const runs = useJson<{ runs: ControlActivity[] }>("/api/runs?page_size=100");
  const events = useJson<{ events: ControlActivity[] }>("/api/events?page_size=100");
  if (runs.loading || events.loading || runs.error || events.error || !runs.data || !events.data) return <StatePanel loading={runs.loading || events.loading} error={runs.error || events.error} />;
  const rows = [...runs.data.runs, ...events.data.events];
  const source = (name: string): string => { const key = `activity.source.${name}`; return hasMessage(key) ? t(key) : name; };
  return <><Header title={t("activity.title")} detail={t("activity.detail", { count: rows.length })} /><section className="control-card">
    <Table label={t("activity.title")} columns={[t("ctl.col.status"), t("activity.col.name"), t("activity.col.time"), t("activity.col.source")]}>{rows.map((row) => <tr key={`${row.source}-${row.id}`}>
      <td><ActivityStatus status={row.status} /></td><td><ServerText value={row.name} /></td><td>{formatDate(row.timestamp)}</td><td>{source(row.source)}</td></tr>)}</Table></section></>;
}

export function SystemPage(): ReactElement {
  const t = useT();
  const result = useJson<Record<string, unknown>>("/api/system");
  if (result.loading || result.error || !result.data) return <StatePanel loading={result.loading} error={result.error} />;
  return <><Header title={t("system.title")} detail={t("system.detail")} /><section className="control-card"><dl className="control-details">
    {Object.entries(result.data).map(([key, value]) => <div key={key}><dt>{key.replaceAll("_", " ")}</dt><dd>{formatCell(value)}</dd></div>)}</dl></section></>;
}

export type WriteAccess = { auth: ControlAuth; pairingOffered: boolean; onSessionLost: (error: unknown) => void };

export function ApprovalsSurface({ access, focus }: { access: WriteAccess; focus: string | null }): ReactElement {
  const t = useT();
  const inbox = useJson<DecisionInbox>("/api/decision-inbox");
  if (inbox.loading || inbox.error || !inbox.data) return <StatePanel loading={inbox.loading} error={inbox.error} />;
  return <><Header title={t("approvals.title")} detail={t("approvals.detail")} /><ApprovalsPage {...access} items={inbox.data.items} focus={focus} /></>;
}

export function WorkRequestSurface({ access }: { access: WriteAccess }): ReactElement {
  const t = useT();
  const projects = useJson<{ projects: Project[] }>("/api/projects?page_size=100");
  if (projects.loading || projects.error || !projects.data) return <StatePanel loading={projects.loading} error={projects.error} />;
  return <><Header title={t("newWork.title")} detail={t("newWork.detail")} /><WorkRequestPage {...access} projects={projects.data.projects} /></>;
}
