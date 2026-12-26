// SPDX-License-Identifier: AGPL-3.0-only
// "Suggest a model": which authorized model on this computer suits the kind of question, with the measured reasons. It
// changes the choice only when the person presses the button for it.
import { useState, type ReactElement } from "react";
import { TASKS, suggestModel, type ConsideredModel, type Suggestion, type Task } from "./ai-options-api";
import { reasonKey } from "./chat-view";
import type { ControlAuth } from "./control-auth";
import { hasMessage, useT } from "./i18n";
import { Failed } from "./product-ui";

/** The size of a text in tokens, rather too high than too low: one for each Chinese character, a third of the rest. */
export function roughTokens(text: string): number {
  const wide = (text.match(/[\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef]/g) ?? []).length;
  return wide + Math.ceil((text.length - wide) / 3);
}

function Considered({ item }: { item: ConsideredModel }): ReactElement {
  const t = useT();
  const words = item.reasons.map((code) => { const key = `advice.reason.${code}`; return hasMessage(key) ? t(key) : code; });
  return <li><strong>{item.model}</strong> · {item.provider_id}: {words.join(" · ")}
    {item.success_floor !== null && <> · {t("advice.floor", { percent: Math.round(item.success_floor * 100) })}</>}
    {item.first_token_seconds !== null && <> · {t("advice.latency", { seconds: item.first_token_seconds.toFixed(1) })}</>}
    {item.memory_basis === "WHOLE_CARD" && <> · {t("advice.wholeCard")}</>}
    {item.resource_reasons.length > 0 && <small> {item.resource_reasons.map((code) => <code key={code}>{code} </code>)}</small>}</li>;
}

export type ModelAdviceProps = { auth: ControlAuth; projectId: string; question: string; task: Task; onTask: (task: Task) => void; onUse: (providerId: string, modelRef: string) => void };

export function ModelAdvice({ auth, projectId, question, task, onTask, onUse }: ModelAdviceProps): ReactElement {
  const t = useT();
  const [found, setFound] = useState<Suggestion | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  async function ask(): Promise<void> {
    setBusy(true);
    setError(null);
    try { setFound(await suggestModel(auth, projectId, task, roughTokens(question))); } catch (failure) { setFound(null); setError(failure); } finally { setBusy(false); }
  }
  const best = found?.suggested ?? null;
  const advice = found ? `advice.tier.${found.advice?.reason}` : "";
  return <details data-testid="model-advice"><summary>{t("advice.title")}</summary>
    <label className="chat-field">{t("advice.task")}<select className="control-input" name="advice-task" value={task} onChange={(event) => { onTask(event.target.value as Task); setFound(null); }}>
      {TASKS.map((item) => <option key={item} value={item}>{t(`advice.task.${item}`)}</option>)}</select></label>
    <button className="control-button" type="button" disabled={busy} onClick={() => void ask()}>{t(busy ? "advice.busy" : "advice.ask")}</button>
    {found && <div role="status" data-testid="advice-result">
      {best ? <p>{t("advice.best", { model: best.model })} <button className="control-button" type="button" onClick={() => onUse(best.provider_id, best.model_ref)}>{t("advice.use")}</button></p> : <p>{t("advice.none")}</p>}
      <ul className="chat-list">{found.considered.map((item) => <Considered key={`${item.provider_id}${item.model_ref}`} item={item} />)}
        {found.refused.map((item) => <li key={`${item.provider_id}${item.model}`}>{item.model} · {item.provider_id}: {t(reasonKey(item.code))} <code>{item.code}</code></li>)}</ul>
      {hasMessage(advice) && <p className="control-muted" data-testid="advice-tier">{t(advice)}{found.advice.thin_evidence ? ` ${t("advice.thin")}` : ""}</p>}
      <p className="control-muted">{t("advice.how")}</p></div>}
    {Boolean(error) && <Failed error={error} />}
  </details>;
}
