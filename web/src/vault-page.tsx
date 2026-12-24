// SPDX-License-Identifier: AGPL-3.0-only
// Obsidian: the notes of one project (as a ZIP, or in the vault folder the operator configured) and the way back for
// edits. An edit is shown next to the present text first; importing it only creates a proposal.
import { useState, type ReactElement } from "react";
import { hasControlAuth } from "./control-auth";
import { ServerText } from "./status-label";
import { useT } from "./i18n";
import { useFormatDate } from "./i18n/page-locale";
import { OperatorOnly } from "./knowledge-action";
import { downloadNotes, exportVault, importEdits, vaultPreview, vaultStatus, type VaultEdit, type VaultExport, type VaultStatus } from "./memory-api";
import type { ProjectPageProps } from "./memory-page";
import { listProjects } from "./product-api";
import { useLoad } from "./product-load";
import { Completed, Disabled, Empty, Loading, Section } from "./product-ui";
import { codeText, PageTitle, ProjectSelect, useAction, WorkFailed, type Access } from "./work-ui";

export function VaultPage({ auth, onSessionLost, selected, onSelect }: ProjectPageProps): ReactElement {
  const t = useT();
  const allowed = hasControlAuth(auth);
  const projects = useLoad(allowed ? () => listProjects(auth) : null, [auth, allowed], onSessionLost);
  if (!allowed) return <Disabled reason={t("auth.required")} />;
  const list = projects.data?.projects ?? [];
  const projectId = list.find((project) => project.id === selected)?.id ?? list[0]?.id ?? null;
  return <>
    <PageTitle title="vault.title" detail="vault.detail" />
    {projects.loading && !projects.data && <Loading />}
    {Boolean(projects.error) && <WorkFailed error={projects.error} onRetry={projects.reload} />}
    {projects.data && !list.length && <Disabled reason={t("map.noProjects")} />}
    {projectId && <><ProjectSelect projects={list} value={projectId} onChange={onSelect} />
      <ProjectVault key={projectId} auth={auth} onSessionLost={onSessionLost} projectId={projectId} /></>}
  </>;
}

function ProjectVault({ auth, onSessionLost, projectId }: Access & { projectId: string }): ReactElement {
  const [round, setRound] = useState(0);
  const status = useLoad(() => vaultStatus(auth, projectId), [auth, projectId, round], onSessionLost);
  const found = status.data?.vault;
  return <>
    {status.loading && !found && <Loading />}
    {Boolean(status.error) && <WorkFailed error={status.error} onRetry={status.reload} />}
    {found && <ExportSection auth={auth} onSessionLost={onSessionLost} projectId={projectId} vault={found} onExported={() => setRound((value) => value + 1)} />}
    {found?.state === "READY" && <ImportSection key={round} auth={auth} onSessionLost={onSessionLost} projectId={projectId} />}
  </>;
}

function save(file: Blob, name: string): void {
  const url = URL.createObjectURL(file);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  URL.revokeObjectURL(url);
}

type ExportSectionProps = Access & { projectId: string; vault: VaultStatus; onExported: () => void };

function ExportSection({ auth, onSessionLost, projectId, vault, onExported }: ExportSectionProps): ReactElement {
  const t = useT();
  const date = useFormatDate();
  const action = useAction(onSessionLost);
  const [report, setReport] = useState<VaultExport | null>(null);
  const ready = vault.state === "READY";
  const words = { vault: vault.vault ?? "", setting: vault.setting };
  const state = `vault.state.${vault.state}` as const;
  return <Section title={t("vault.export")} testId="vault-export">
    <p>{state === "vault.state.READY" || state === "vault.state.VAULT_NOT_CONFIGURED" || state === "vault.state.VAULT_NOT_FOUND" || state === "vault.state.VAULT_PATH_NOT_ABSOLUTE" ? t(state, words) : <ServerText value={vault.state} />}</p>
    {ready && <p>{vault.exported_at ? t("vault.last", { date: date(vault.exported_at), notes: vault.notes, folder: vault.folder ?? "" }) : t("vault.never")}</p>}
    <p className="control-muted">{t("vault.ceiling", { level: vault.max_classification })}</p>
    {Boolean(action.error) && <WorkFailed error={action.error} onRetry={action.clear} />}
    {report && <ExportReport report={report} />}
    <div className="product-actions"><button className="control-button" type="button" disabled={action.busy}
      onClick={() => { void action.run(async () => save(await downloadNotes(auth, projectId), `pados-notes-${projectId.slice(0, 8)}.zip`)); }}>{t("vault.download")}</button></div>
    {ready && <OperatorOnly auth={auth} label={t("vault.write")} busy={action.busy} onConfirm={(operator) => { void action.run(async () => { setReport((await exportVault(operator, projectId)).export); onExported(); }); }}>
      <p>{t("vault.write.hint")}</p></OperatorOnly>}
  </Section>;
}

function ExportReport({ report }: { report: VaultExport }): ReactElement {
  const t = useT();
  const { documents = 0, memory = 0, decisions = 0 } = report.left_out;
  return <><Completed message={t("vault.done", { written: report.written, unchanged: report.unchanged, removed: report.removed })} />
    {documents + memory + decisions > 0 && <p>{t("vault.left_out", { documents, memory, decisions })}</p>}
    {report.map && report.map !== "LEFT_ALONE" && <p>{t("library.canvas.written")}</p>}
    {report.skipped.length > 0 && <details className="product-receipts" open><summary>{t("vault.skipped", { count: report.skipped.length })}</summary>
      <ul>{report.skipped.map((item) => <li key={item.path}>{item.path}: {codeText(t, "vault.reason", item.reason)}</li>)}</ul></details>}</>;
}

function ImportSection({ auth, onSessionLost, projectId }: Access & { projectId: string }): ReactElement {
  const t = useT();
  const action = useAction(onSessionLost);
  const [chosen, setChosen] = useState<ReadonlySet<string>>(new Set());
  const [made, setMade] = useState(0);
  const preview = useLoad(() => vaultPreview(auth, projectId), [auth, projectId], onSessionLost);
  const edits = preview.data?.edits ?? [];
  const picked = edits.filter((edit) => edit.status === "READY" && chosen.has(edit.path));
  const toggle = (path: string): void => setChosen((before) => { const next = new Set(before); if (!next.delete(path)) next.add(path); return next; });
  const send = (): void => { void action.run(async () => { const { proposals } = await importEdits(auth, projectId, picked); setMade(proposals.length); setChosen(new Set()); preview.reload(); }); };
  return <Section title={t("vault.import")} testId="vault-import"><p>{t("vault.import.hint")}</p>
    {preview.loading && !preview.data && <Loading />}
    {Boolean(preview.error) && <WorkFailed error={preview.error} onRetry={preview.reload} />}
    {preview.data && !edits.length && <Empty messageKey="vault.import.empty" />}
    {edits.map((edit) => <EditCard key={edit.path} edit={edit} chosen={chosen.has(edit.path)} onToggle={() => toggle(edit.path)} />)}
    {Boolean(action.error) && <WorkFailed error={action.error} onRetry={() => { action.clear(); preview.reload(); }} />}
    {made > 0 && <Completed message={t("vault.import.done", { count: made })} />}
    <div className="product-actions"><button className="control-button" type="button" onClick={preview.reload}>{t("map.refresh")}</button>
      <button className="control-button product-primary" type="button" disabled={action.busy || !picked.length} onClick={send}>{t("vault.import.send", { count: picked.length })}</button></div>
  </Section>;
}

function EditCard({ edit, chosen, onToggle }: { edit: VaultEdit; chosen: boolean; onToggle: () => void }): ReactElement {
  const t = useT();
  const ready = edit.status === "READY";
  return <article className="work-item" data-testid="vault-edit" data-status={edit.status}><h3>{edit.title}</h3>
    <p><span className={`work-chip ${ready ? "work-chip-done" : "work-chip-blocked"}`}>{codeText(t, "vault.edit", edit.status)}</span> <small className="control-muted">{codeText(t, "vault.target", edit.target)}</small></p>
    <small className="control-muted memory-text">{edit.path}</small>
    {edit.status === "INVALID" && <p className="work-refusal">{codeText(t, "vault.invalid", edit.reason)}</p>}
    {edit.changes.map((change) => <div className="work-fields" key={change.name}>
      {change.before && <div><small className="control-muted">{t("vault.before")}</small><pre className="product-pre">{change.before}</pre></div>}
      <div><small className="control-muted">{t("vault.after")}</small><pre className="product-pre">{change.after}</pre></div></div>)}
    {ready && <label className="work-check"><input type="checkbox" checked={chosen} onChange={onToggle} />{t("vault.import.choose", { title: edit.title })}</label>}
  </article>;
}
