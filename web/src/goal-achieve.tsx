// SPDX-License-Identifier: AGPL-3.0-only
// 達成目標: the numbers behind a goal, and the person's own statement that it is achieved. PADOS never closes a goal itself.
import { useState, type FormEvent, type ReactElement } from "react";
import { useT } from "./i18n";
import type { Goal, GoalOutcome, GoalProgress } from "./work-types";
import { Field } from "./work-ui";

export const openWork = (progress: GoalProgress): boolean => progress.tasks_done < progress.tasks || progress.results_waiting > 0;

export function GoalNumbers({ progress }: { progress: GoalProgress }): ReactElement {
  const t = useT();
  return <div data-testid="goal-progress"><p>{t("achieve.tasks", { done: progress.tasks_done, total: progress.tasks })}{progress.tasks_failed > 0 && ` · ${t("achieve.failed", { count: progress.tasks_failed })}`}
    {` · ${t("achieve.results", { accepted: progress.results_accepted, waiting: progress.results_waiting })}`}</p>
    {progress.tasks > 0 && <progress className="goal-progress" max={progress.tasks} value={progress.tasks_done} aria-label={t("achieve.tasks", { done: progress.tasks_done, total: progress.tasks })} />}</div>;
}

type AchieveProps = { goal: Goal; progress: GoalProgress; busy: boolean; onAchieve: (outcome: GoalOutcome, note: string, openWorkSeen: boolean) => Promise<boolean>; onCancel: () => void };

export function AchieveForm({ goal, progress, busy, onAchieve, onCancel }: AchieveProps): ReactElement {
  const t = useT();
  const [outcome, setOutcome] = useState<GoalOutcome>("ACHIEVED");
  const [note, setNote] = useState("");
  const [seen, setSeen] = useState(false);
  const unfinished = openWork(progress);
  const submit = (event: FormEvent): void => { event.preventDefault(); void onAchieve(outcome, note, seen).then((done) => { if (done) onCancel(); }); };
  return <form className="control-form work-form" onSubmit={submit} data-testid="achieve-form"><h3>{t("achieve.title")}</h3>
    <p className="control-muted">{t("achieve.detail")}</p>
    <ul className="map-plain">{goal.success_criteria.map((item, index) => <li key={index}>{item}</li>)}</ul>
    <label className="work-field">{t("achieve.outcome")}<select className="control-input" name="outcome" value={outcome} onChange={(event) => setOutcome(event.target.value === "PARTIALLY_ACHIEVED" ? "PARTIALLY_ACHIEVED" : "ACHIEVED")}>
      <option value="ACHIEVED">{t("achieve.ACHIEVED")}</option><option value="PARTIALLY_ACHIEVED">{t("achieve.PARTIALLY_ACHIEVED")}</option></select></label>
    <Field label={t("achieve.note")} name="achieve-note" rows={3} value={note} onChange={setNote} />
    {unfinished && <label className="work-check"><input type="checkbox" name="open-work-seen" checked={seen} onChange={(event) => setSeen(event.target.checked)} />{t("achieve.openWork")}</label>}
    <div className="product-actions"><button className="control-button product-primary" type="submit" disabled={busy || (unfinished && !seen)}>{t("achieve.submit")}</button>
      <button className="control-button" type="button" onClick={onCancel}>{t("work.cancel")}</button></div></form>;
}
