// SPDX-License-Identifier: AGPL-3.0-only
// "Suggest tasks" on a goal: ask the local model, correct its rows, save the chosen ones as ordinary task drafts.
import { useState, type ReactElement } from "react";
import type { ControlAuth } from "./control-auth";
import { useT } from "./i18n";
import { KindSelect } from "./kind-form";
import { useLoad } from "./product-load";
import { Completed, Loading } from "./product-ui";
import { requestKey } from "./request-key";
import { chosenTasks, kindNeedsMore, rowsReady, suggestionRows, type SuggestionRow, type Suggestions } from "./task-suggestions";
import type { GoalClient } from "./work-api";
import { listKinds, type WorkKindView } from "./work-kinds";
import type { GoalPage } from "./work-types";
import { Field, useAction, WorkFailed, type Access } from "./work-ui";

type SuggestionsProps = Access & { projectId: string; client: GoalClient; onPage: (page: GoalPage) => void };

export function TaskSuggestions({ auth, onSessionLost, projectId, client, onPage }: SuggestionsProps): ReactElement {
  const t = useT();
  const action = useAction(onSessionLost);
  const [found, setFound] = useState<Suggestions | null>(null);
  const [asking, setAsking] = useState(false);
  const [saved, setSaved] = useState(0);
  const ask = async (): Promise<void> => {
    setAsking(true);
    setSaved(0);
    await action.run(async () => { setFound(await client.suggest()); });
    setAsking(false);
  };
  return <details className="product-audit" data-testid="task-suggestions"><summary>{t("suggest.title")}</summary><p className="control-muted">{t("suggest.detail")}</p>
    {asking && <Loading label={t("suggest.wait")} />}
    {Boolean(action.error) && <WorkFailed error={action.error} />}
    {saved > 0 && <Completed message={t("suggest.saved", { count: saved })} />}
    <div className="product-actions"><button className="control-button" type="button" disabled={action.busy} onClick={() => void ask()}>{t(found ? "suggest.again" : "suggest.ask")}</button>
      {found && <button className="control-button" type="button" disabled={action.busy} onClick={() => setFound(null)}>{t("suggest.discard")}</button>}</div>
    {found && !asking && <SuggestedRows found={found} auth={auth} projectId={projectId} busy={action.busy}
      onSave={(tasks, key) => void action.run(async () => { onPage(await client.saveSuggestions(tasks, key)); setFound(null); setSaved(tasks.length); })} />}</details>;
}

type RowsProps = { found: Suggestions; auth: ControlAuth; projectId: string; busy: boolean; onSave: (tasks: ReturnType<typeof chosenTasks>, key: string) => void };

function SuggestedRows({ found, auth, projectId, busy, onSave }: RowsProps): ReactElement {
  const t = useT();
  const kinds = useLoad(() => listKinds(auth, projectId), [auth, projectId]);
  const [rows, setRows] = useState(() => suggestionRows(found));
  const [key] = useState(() => requestKey("web-suggest"));
  const known = kinds.data?.kinds ?? [];
  const change = (name: string, next: Partial<SuggestionRow>): void => setRows(rows.map((row) => row.key === name ? { ...row, ...next } : row));
  const save = (): void => { const tasks = chosenTasks(rows, known); onSave(tasks, key.of(tasks)); };
  return <><p className="work-note" data-testid="suggestion-label">{t("suggest.label", { model: found.model })}</p>
    {found.dependencies_left_out > 0 && <p className="control-muted">{t("suggest.leftOut", { count: found.dependencies_left_out })}</p>}
    {Boolean(kinds.error) && <WorkFailed error={kinds.error} onRetry={kinds.reload} />}
    {rows.map((row) => <SuggestedRow key={row.key} row={row} rows={rows} kinds={known} onRow={(next) => change(row.key, next)} />)}
    <div className="product-actions"><button className="control-button product-primary" type="button" disabled={busy || !kinds.data || !rowsReady(rows)} onClick={save}>{t("suggest.save", { count: rows.filter((row) => row.chosen).length })}</button></div></>;
}

type RowProps = { row: SuggestionRow; rows: readonly SuggestionRow[]; kinds: readonly WorkKindView[]; onRow: (next: Partial<SuggestionRow>) => void };

function SuggestedRow({ row, rows, kinds, onRow }: RowProps): ReactElement {
  const t = useT();
  const needs = rows.filter((item) => row.depends_on.includes(item.key));
  return <fieldset className="product-capabilities" data-testid="suggested-task"><legend>{row.title || row.key}</legend>
    <label className="work-check"><input type="checkbox" checked={row.chosen} onChange={(event) => onRow({ chosen: event.target.checked })} />{t("suggest.take")}</label>
    <Field label={t("task.title")} name="suggested-title" value={row.title} onChange={(title) => onRow({ title })} />
    <Field label={t("task.description")} name="suggested-description" rows={2} value={row.description} onChange={(description) => onRow({ description })} />
    <KindSelect label={t("task.kind")} name="suggested-kind" kinds={kinds} value={row.work_kind ?? ""} manual={t("task.kind.MANUAL")} onChange={(kind) => onRow({ work_kind: kind || null })} />
    {kinds.length > 0 && kindNeedsMore(kinds, row.work_kind) && <small className="work-note">{t("suggest.needsInputs")}</small>}
    <p className="control-muted">{t("suggest.waitsFor")}: {needs.length === 0 && t("suggest.nothing")}</p>
    {needs.length > 0 && <ul className="map-plain">{needs.map((item) => <li key={item.key}><label className="work-check"><input type="checkbox" checked onChange={() => onRow({ depends_on: row.depends_on.filter((key) => key !== item.key) })} />{item.title}</label></li>)}</ul>}</fieldset>;
}
