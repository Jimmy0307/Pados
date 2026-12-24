// SPDX-License-Identifier: AGPL-3.0-only
// The buttons of a run or a recovery item: exactly the actions the server offered. One that needs the control token is
// shown disabled with the reason in a paired browser, together with the terminal command that does the same.
import type { ReactElement } from "react";
import { isOperatorAuth, type ControlAuth } from "./control-auth";
import { useT, type MessageKey } from "./i18n";
import { newKey } from "./product-flow";
import { runAction } from "./work-api";
import type { RunAction } from "./work-types";
import { useAction, WorkFailed } from "./work-ui";

const LABELS: Readonly<Record<string, MessageKey>> = {
  start: "action.start", step: "action.step", reconcile: "action.reconcile", pause: "action.pause", resume: "action.resume", cancel: "action.cancel", close: "outputs.close",
};
const CLI_LOOP: Readonly<Record<string, string>> = { pause: "pause", resume: "resume" };

type RunActionsProps = { id: string; actions: readonly RunAction[]; auth: ControlAuth; onDone: () => void; onSessionLost?: (error: unknown) => void };

export function RunActions({ id, actions, auth, onDone, onSessionLost }: RunActionsProps): ReactElement | null {
  const t = useT();
  const action = useAction(onSessionLost);
  const operator = isOperatorAuth(auth);
  const refused = operator ? [] : actions.filter((item) => item.authority === "CONTROL_TOKEN");
  const press = (item: RunAction): void => {
    if (item.id === "cancel" && !window.confirm(t("action.cancel.ask"))) return;
    void action.run(async () => { await runAction(auth, item, newKey(`web-${item.id}`)); onDone(); });
  };
  if (!actions.length) return null;
  return <>
    <div className="product-actions">{actions.map((item) => <button key={item.id} className="control-button" type="button" disabled={action.busy || (item.authority === "CONTROL_TOKEN" && !operator)} onClick={() => press(item)}>
      {t(LABELS[item.id] ?? "action.unknown")}</button>)}</div>
    {refused.length > 0 && <p className="control-muted">{t("action.needsToken")} {refused.filter((item) => CLI_LOOP[item.id]).map((item) => <code key={item.id} className="work-command">pados loop {CLI_LOOP[item.id]} --loop-id {id}</code>)}</p>}
    {Boolean(action.error) && <WorkFailed error={action.error} onRetry={() => { action.clear(); onDone(); }} />}
  </>;
}
