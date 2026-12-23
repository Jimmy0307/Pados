// SPDX-License-Identifier: AGPL-3.0-only
// Rename, archive and restore a project, and take its plan out as a file or bring one in after a preview.
import { useState, type ChangeEvent, type FormEvent, type ReactElement } from "react";
import { useT } from "./i18n";
import { readPlanFile } from "./planning";
import { applyImport, exportPlan, exportTasksCsv, previewImport, renameProject, setProjectArchived } from "./planning-api";
import type { ImportPreview, PlanFile } from "./planning-types";
import type { ProductProject } from "./product-api";
import { Section } from "./product-ui";
import { requestKey } from "./request-key";
import { Field, useAction, WorkFailed, type Access } from "./work-ui";

type ProjectToolsProps = Access & { project: ProductProject; onChanged: () => void };
export const isArchived = (project: Pick<ProductProject, "status">): boolean => project.status?.toLowerCase() === "archived";

function saveFile(name: string, content: string, type: string): void {
  const address = URL.createObjectURL(new Blob([content], { type }));
  const link = document.createElement("a");
  link.href = address;
  link.download = name;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(address), 1000);
}

export function ProjectTools({ auth, onSessionLost, project, onChanged }: ProjectToolsProps): ReactElement {
  const t = useT();
  const action = useAction(onSessionLost);
  const archived = isArchived(project);
  const archive = (): void => {
    if (!window.confirm(t(archived ? "tools.restore.ask" : "tools.archive.ask", { name: project.name }))) return;
    void action.run(async () => { await setProjectArchived(auth, project, !archived); onChanged(); });
  };
  const json = (): void => { void action.run(async () => { const file = await exportPlan(auth, project.id); saveFile(file.file_name, JSON.stringify(file.document, null, 2), "application/json"); }); };
  const csv = (): void => { void action.run(async () => { const file = await exportTasksCsv(auth, project.id); saveFile(file.file_name, file.content, "text/csv;charset=utf-8"); }); };
  return <Section title={t("tools.title")} testId="project-tools">
    {archived && <p className="work-note">{t("tools.archived.note")}</p>}
    {!archived && <Rename key={`${project.name}\n${project.description}`} project={project} auth={auth} onSessionLost={onSessionLost} onChanged={onChanged} />}
    <h3>{t("tools.files")}</h3><p className="control-muted">{t("tools.files.detail")}</p>
    <div className="product-actions"><button className="control-button" type="button" disabled={action.busy} onClick={json}>{t("tools.export.json")}</button>
      <button className="control-button" type="button" disabled={action.busy} onClick={csv}>{t("tools.export.csv")}</button></div>
    {!archived && <ImportPlan project={project} auth={auth} onSessionLost={onSessionLost} onChanged={onChanged} />}
    <h3>{t(archived ? "tools.restore" : "tools.archive")}</h3><p className="control-muted">{t("tools.archive.detail")}</p>
    <div className="product-actions"><button className="control-button" type="button" disabled={action.busy} onClick={archive}>{t(archived ? "tools.restore" : "tools.archive")}</button></div>
    {Boolean(action.error) && <WorkFailed error={action.error} onRetry={() => { action.clear(); onChanged(); }} />}
  </Section>;
}

function Rename({ project, auth, onSessionLost, onChanged }: ProjectToolsProps): ReactElement {
  const t = useT();
  const action = useAction(onSessionLost);
  const [form, setForm] = useState({ name: project.name, description: project.description ?? "" });
  const same = form.name.trim() === project.name && form.description.trim() === (project.description ?? "");
  const submit = (event: FormEvent): void => { event.preventDefault(); void action.run(async () => { await renameProject(auth, project, form.name, form.description); onChanged(); }); };
  return <form className="control-form work-form" data-testid="rename-project" onSubmit={submit}><h3>{t("tools.rename")}</h3>
    <Field label={t("projects.name")} name="project-name" value={form.name} maxLength={120} hint={t("tools.rename.hint")} onChange={(name) => setForm({ ...form, name })} />
    <Field label={t("projects.description")} name="project-description" rows={2} value={form.description} onChange={(description) => setForm({ ...form, description })} />
    {Boolean(action.error) && <WorkFailed error={action.error} onRetry={() => { action.clear(); onChanged(); }} />}
    <div className="product-actions"><button className="control-button" type="submit" disabled={action.busy || same || !form.name.trim()}>{t("work.save")}</button></div></form>;
}

type Chosen = { document: PlanFile; preview: ImportPreview };

function ImportPlan({ project, auth, onSessionLost, onChanged }: ProjectToolsProps): ReactElement {
  const t = useT();
  const action = useAction(onSessionLost);
  const [chosen, setChosen] = useState<Chosen | null>(null);
  const [note, setNote] = useState<"" | "tools.import.notJson" | "tools.import.done">("");
  const [key] = useState(() => requestKey("web-import"));
  const pick = async (event: ChangeEvent<HTMLInputElement>): Promise<void> => {
    const input = event.currentTarget, file = input.files?.[0];
    setChosen(null); setNote(""); action.clear();
    if (!file) return;
    const document = readPlanFile(await file.text());
    input.value = ""; // the same file can be chosen again after it was corrected
    if (!document) { setNote("tools.import.notJson"); return; }
    await action.run(async () => { setChosen({ document, preview: await previewImport(auth, project.id, document) }); });
  };
  const apply = async ({ document, preview }: Chosen): Promise<void> => {
    if (await action.run(async () => { await applyImport(auth, project.id, document, preview.digest, key.of(preview.digest)); })) { key.settle(); setChosen(null); setNote("tools.import.done"); onChanged(); }
  };
  return <div data-testid="import-plan"><label className="work-field">{t("tools.import")}<input className="control-input" type="file" name="plan-file" accept=".json,application/json" disabled={action.busy} onChange={(event) => void pick(event)} /></label>
    <div role="status" aria-live="polite">{note && <p className="work-note">{t(note)}</p>}</div>
    {Boolean(action.error) && <WorkFailed error={action.error} />}
    {chosen && <ImportSummary preview={chosen.preview} busy={action.busy} onApply={() => void apply(chosen)} onCancel={() => setChosen(null)} />}</div>;
}

function ImportSummary({ preview, busy, onApply, onCancel }: { preview: ImportPreview; busy: boolean; onApply: () => void; onCancel: () => void }): ReactElement {
  const t = useT();
  const left = preview.left_out;
  return <div className="work-item" data-testid="import-preview"><h3>{t("tools.import.preview", { name: preview.source_project })}</h3>
    <ul className="product-doc-list">{preview.goals.map((goal, index) => <li key={index}><span><strong>{goal.objective}</strong> <small>{t("tools.import.goal", { tasks: goal.tasks, dependencies: goal.dependencies })}</small>
      {Boolean(goal.tasks_without_kind) && <small className="work-refusal"> {t("tools.import.withoutKind", { count: goal.tasks_without_kind ?? 0 })}</small>}
      {goal.same_name_exists && <small className="work-refusal"> {t("tools.import.sameName")}</small>}</span></li>)}</ul>
    <p>{t("tools.import.milestones", { made: preview.milestones_new, used: preview.milestones_reused })}</p>
    {left.links_to_other_goals + left.closed_goals > 0 && <p className="control-muted">{t("tools.import.leftOut", { links: left.links_to_other_goals, goals: left.closed_goals })}</p>}
    <p className="control-muted">{t("tools.import.note")}</p>
    <div className="product-actions"><button className="control-button product-primary" type="button" disabled={busy || !preview.goals.length} onClick={onApply}>{t("tools.import.apply")}</button>
      <button className="control-button" type="button" onClick={onCancel}>{t("work.cancel")}</button></div></div>;
}
