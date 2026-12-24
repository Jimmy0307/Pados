// SPDX-License-Identifier: AGPL-3.0-only
// 維運 (Operations) page. Every section loads by itself, so one part that fails does not hide the others. The only action
// that deletes is the cleanup, only with the control token, and only for the preview on the screen; a paired browser sees
// the same preview and the command. Creating and restoring a backup stay in the terminal: PADOS must be stopped for
// them, and a passphrase typed there does not pass through a browser.
import { useState, type ReactElement } from "react";
import { hasControlAuth, isOperatorAuth, type ControlAuth } from "./control-auth";
import { useT, type MessageKey } from "./i18n";
import { useFormatDate } from "./i18n/page-locale";
import { AuditSection } from "./operations-audit";
import { BackupsSection } from "./operations-backups";
import {
  cleanupCommand, cleanupPreview, confirmCleanup, operationsHealth, operationsSummary, storageDuplicates, storageUsage,
  type CleanupPreview, type CleanupResult, type Duplicates, type Health, type OperationsSummary, type StorageUsage,
} from "./operations";
import { Answer, Command, Status, type SectionProps } from "./operations-parts";
import { useLoad } from "./product-load";
import { Completed, Disabled, Failed, Loading, Section } from "./product-ui";
import { formatBytes } from "./resources";
import { NameLabel, ServerText } from "./status-label";

export function OperationsPage({ auth, onSessionLost }: SectionProps): ReactElement {
  const t = useT();
  const [round, setRound] = useState(0);
  if (!hasControlAuth(auth)) return <Disabled reason={t("auth.required")} />;
  const props = { auth, onSessionLost };
  return <>
    <div className="control-heading"><div><span className="control-eyebrow">PADOS</span><h1>{t("ops.title")}</h1><p>{t("ops.detail")}</p></div>
      <button className="control-button" type="button" onClick={() => setRound((value) => value + 1)}>{t("ops.refresh")}</button></div>
    <div key={round} data-testid="operations">
      <HealthSection {...props} />
      <StorageSection {...props} />
      <CleanupSection {...props} />
      <BackupsSection {...props} />
      <SummarySections {...props} />
      <AuditSection {...props} />
    </div>
  </>;
}

function HealthSection({ auth, onSessionLost }: SectionProps): ReactElement {
  const t = useT();
  const loaded = useLoad(() => operationsHealth(auth), [auth], onSessionLost);
  return <Section title={t("ops.health")} testId="ops-health"><Answer loaded={loaded}>{(health) => <HealthView health={health} />}</Answer></Section>;
}

export function HealthView({ health }: { health: Health }): ReactElement {
  const t = useT();
  return <>
    <div className="control-row"><span>{t("ops.health.overall")} · {health.version}</span><span><Status value={health.status} /></span></div>
    <ul className="res-list">{health.checks.map((check) => <li key={check.name}><strong><NameLabel group="check" name={check.name} /></strong>
      <small>{check.required ? t("ops.health.required") : t("ops.health.optional")}</small><Status value={check.status} />{check.reason && <ServerText value={check.reason} />}</li>)}</ul>
    <p className="control-muted">{t("ops.health.doctor")}</p>
    <Command lines={[["pados", "doctor"].join(" ")]} />
  </>;
}

function StorageSection({ auth, onSessionLost }: SectionProps): ReactElement {
  const t = useT();
  const loaded = useLoad(() => storageUsage(auth), [auth], onSessionLost);
  return <Section title={t("ops.storage")} testId="ops-storage">
    <Answer loaded={loaded}>{(usage) => <StorageView usage={usage} />}</Answer>
    <DuplicatesPart auth={auth} onSessionLost={onSessionLost} />
  </Section>;
}

export function StorageView({ usage }: { usage: StorageUsage }): ReactElement {
  const t = useT();
  const columns: MessageKey[] = ["ops.storage.project", "ops.storage.documents", "library.storage.originals", "ops.storage.evidence", "ops.storage.used", "ops.storage.budget", "ops.storage.state"];
  return <>
    {usage.projects.length === 0 ? <p className="product-empty">{t("ops.storage.none")}</p>
      : <div className="control-table-wrap" tabIndex={0}><table className="control-table"><thead><tr>{columns.map((key) => <th key={key}>{t(key)}</th>)}</tr></thead>
        <tbody>{usage.projects.map((project) => <tr key={project.project_id}><td>{project.name}</td><td>{formatBytes(project.document_bytes)}</td><td>{formatBytes(project.original_bytes ?? null)}</td><td>{formatBytes(project.evidence_bytes)}</td>
          <td>{formatBytes(project.used_bytes)}</td><td>{formatBytes(project.budget_bytes)}</td><td><Status value={project.state} /></td></tr>)}</tbody></table></div>}
    {usage.projects.some((project) => project.budget_bytes === null) && <p className="control-muted">{t("ops.storage.noBudget")}</p>}
    {Boolean(usage.evidence_without_known_job_bytes) && <p className="control-muted">{t("ops.storage.orphans", { size: formatBytes(usage.evidence_without_known_job_bytes) })}</p>}
    {usage.truncated && <p className="res-unknown-note">{t("ops.storage.truncated")}</p>}
    <h3>{t("ops.models")}</h3>
    <p className="control-muted">{t("ops.models.help")}</p>
    <ul className="res-list">{usage.model_caches.map((row) => <li key={row.cache}><strong>{row.cache}</strong><Status value={row.status} /><span>{formatBytes(row.bytes)}</span></li>)}</ul>
  </>;
}

function DuplicatesPart({ auth, onSessionLost }: SectionProps): ReactElement {
  const t = useT();
  const [asked, setAsked] = useState(false);
  const loaded = useLoad<Duplicates>(asked ? () => storageDuplicates(auth) : null, [auth, asked], onSessionLost);
  if (!asked) return <div className="product-actions"><button className="control-button" type="button" onClick={() => setAsked(true)}>{t("ops.duplicates")}</button></div>;
  return <Answer loaded={loaded}>{(found) => <p role="status" data-testid="ops-duplicates">
    {t("ops.duplicates.result", { files: found.files_compared, groups: found.groups_found, size: formatBytes(found.extra_bytes) })} {!found.complete && t("ops.duplicates.partial")}</p>}</Answer>;
}

export function className(name: string): MessageKey {
  if (name === "runtime_logs") return "ops.class.runtime_logs";
  if (name === "runtime_cache") return "ops.class.runtime_cache";
  return name === "remote_staging" ? "ops.class.remote_staging" : "ops.class.restore_leftovers";
}

// ``runs`` starts the confirmation again after every attempt: one tick is good for one deletion.
type CleanupState = { busy: boolean; error: unknown; result: CleanupResult | null; runs: number };

function CleanupSection({ auth, onSessionLost }: SectionProps): ReactElement {
  const t = useT();
  const loaded = useLoad(() => cleanupPreview(auth), [auth], onSessionLost);
  const [state, setState] = useState<CleanupState>({ busy: false, error: null, result: null, runs: 0 });
  const remove = async (plan: CleanupPreview): Promise<void> => {
    const runs = state.runs + 1;
    setState({ busy: true, error: null, result: null, runs: state.runs });
    try {
      setState({ busy: false, error: null, result: await confirmCleanup(auth, plan), runs });
    } catch (error) {
      setState({ busy: false, error, result: null, runs });
    }
    loaded.reload();  // a preview is used once: what is shown next is what is there now
  };
  return <Section title={t("ops.cleanup")} testId="ops-cleanup">
    <p className="control-muted">{t("ops.cleanup.help")}</p>
    {state.result && <Completed message={t("ops.cleanup.done", { count: state.result.deleted, size: formatBytes(state.result.bytes_freed) })}>
      {state.result.not_deleted.length > 0 && <span>{t("ops.cleanup.kept", { count: state.result.not_deleted.length })}</span>}</Completed>}
    {Boolean(state.error) && <Failed error={state.error} />}
    <Answer loaded={loaded}>{(plan) => <CleanupView key={`${plan.plan_hash}/${state.runs}`} plan={plan} operator={isOperatorAuth(auth)} busy={state.busy || loaded.loading} onDelete={() => void remove(plan)} />}</Answer>
  </Section>;
}

export function CleanupView({ plan, operator, busy, onDelete }: { plan: CleanupPreview; operator: boolean; busy: boolean; onDelete: () => void }): ReactElement {
  const t = useT();
  const formatDate = useFormatDate();
  const [agreed, setAgreed] = useState(false);
  if (plan.items === 0) return <p data-testid="ops-cleanup-none">{t("ops.cleanup.none")}</p>;
  return <>
    <ul className="res-list">{plan.classes.filter((row) => row.items > 0).map((row) => <li key={row.class}><strong>{t(className(row.class))}</strong>
      <span>{t("ops.cleanup.total", { items: row.items, size: formatBytes(row.bytes) })}</span></li>)}</ul>
    <details><summary>{t("ops.cleanup.files")}</summary><ul className="res-list ops-files">{plan.files.map((file) => <li key={`${file.class}/${file.name}`}><code>{file.name}</code><span>{formatBytes(file.bytes)}</span></li>)}</ul>
      {plan.files_not_listed > 0 && <p>{t("ops.cleanup.more", { count: plan.files_not_listed })}</p>}</details>
    <p className="control-muted">{t("ops.cleanup.expires", { at: formatDate(plan.expires_at) })}</p>
    {operator ? <>
      <label className="ops-check"><input type="checkbox" name="cleanup-agree" checked={agreed} onChange={(event) => setAgreed(event.target.checked)} /> {t("ops.cleanup.confirm")}</label>
      <div className="product-actions"><button className="control-button" type="button" disabled={!agreed || busy} onClick={onDelete}>
        {busy ? t("ops.cleanup.deleting") : t("ops.cleanup.delete", { items: plan.items })}</button></div>
    </> : <><p>{t("ops.cleanup.session")}</p><Command lines={[cleanupCommand(plan)]} /></>}
  </>;
}

function SummarySections({ auth, onSessionLost }: SectionProps): ReactElement {
  const t = useT();
  const loaded = useLoad(() => operationsSummary(auth), [auth], onSessionLost);
  return loaded.data ? <SummaryView summary={loaded.data} />
    : <Section title={t("ops.logs")} testId="ops-logs"><Answer loaded={loaded}>{() => <Loading />}</Answer></Section>;
}

export function SummaryView({ summary }: { summary: OperationsSummary }): ReactElement {
  const t = useT();
  const { logs, metrics } = summary;
  return <>
    <Section title={t("ops.logs")} testId="ops-logs">
      <div className="control-row"><span>{t("ops.logs.directory")}</span><span className="ops-path">{logs.directory}</span></div>
      <div className="control-row"><span>{t("ops.logs.limit")}</span><span>{t("ops.logs.limitValue", { files: logs.max_files, size: formatBytes(logs.max_bytes), total: formatBytes(logs.limit_per_component_bytes) })}</span></div>
      {logs.components.map((row) => <div className="control-row" key={row.component}><span>{row.component}</span><span>{t("ops.logs.component", { files: row.files, size: formatBytes(row.bytes) })}</span></div>)}
      {logs.earlier_files > 0 && <p className="control-muted">{t("ops.logs.earlier", { count: logs.earlier_files })}</p>}
      <p className="control-muted">{t("ops.logs.settings")} {logs.settings.map((name) => <code key={name} className="ops-setting">{name}</code>)}</p>
    </Section>
    <Section title={t("ops.metrics")} testId="ops-metrics">
      <div className="control-row"><span>{t("ops.metrics.endpoint")}</span><span><code>{metrics.endpoint}</code> · {metrics.format}</span></div>
      <div className="control-row"><span>{t("ops.metrics.declared")}</span><span>{metrics.declared}</span></div>
      <div className="control-row"><span>{t("ops.metrics.samples")}</span><span>{metrics.samples}</span></div>
      <div className="control-row"><span>{t("ops.metrics.rejected")}</span><span>{metrics.rejected}</span></div>
      <p className="control-muted">{t("ops.metrics.help")}</p>
    </Section>
  </>;
}
