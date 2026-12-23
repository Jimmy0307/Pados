// SPDX-License-Identifier: AGPL-3.0-only
// The checklist of the first steps on the pages a new person starts on. It goes away by itself when every step is done,
// and when the person hides it; it can be shown again.
import { useEffect, useState, type ReactElement } from "react";
import type { ControlAuth } from "./control-auth";
import { firstSteps, readFacts, type FirstStep, type Facts, type StepState } from "./first-steps";
import { useT, type MessageKey } from "./i18n";
import type { Page } from "./navigation";
import { loadPreferences, savePreferences } from "./preferences";
import { routeHash } from "./router";

const STATE_LABEL: Readonly<Record<StepState, MessageKey>> = { done: "first.state.done", open: "first.state.open", unknown: "first.state.unknown" };
const MARK: Readonly<Record<StepState, string>> = { done: "✓", open: "○", unknown: "?" };

type FirstStepsProps = { auth: ControlAuth; project?: string; /** Changes when the person arrives at a page: the state is read again. */ visit: string; onOpen: (page: Page) => void };

export function FirstSteps({ auth, project, visit, onOpen }: FirstStepsProps): ReactElement | null {
  const t = useT();
  const [facts, setFacts] = useState<Facts | null>(null);
  const [hidden, setHidden] = useState(() => loadPreferences().firstSteps === "hidden");
  useEffect(() => {
    if (hidden) return undefined;
    let live = true;
    void readFacts(auth, project).then((next) => { if (live) setFacts(next); });
    return () => { live = false; };
  }, [auth, project, visit, hidden]);
  const show = (visible: boolean): void => { savePreferences({ firstSteps: visible ? undefined : "hidden" }); setHidden(!visible); };
  if (hidden) return <p className="first-steps-again"><button className="link-button" type="button" onClick={() => show(true)}>{t("first.show")}</button></p>;
  if (!facts) return null;
  const steps = firstSteps(facts);
  const done = steps.filter((step) => step.state === "done").length;
  if (done === steps.length) return null;
  return <section className="control-card first-steps" aria-labelledby="first-steps-title" data-testid="first-steps">
    <div className="control-row"><h2 id="first-steps-title">{t("first.title")}</h2><span className="control-muted">{t("first.progress", { done, count: steps.length })}</span>
      <button className="control-button" type="button" onClick={() => show(false)}>{t("first.hide")}</button></div>
    <ol>{steps.map((step) => <StepRow key={step.id} step={step} onOpen={onOpen} />)}</ol>
  </section>;
}

function StepRow({ step, onOpen }: { step: FirstStep; onOpen: (page: Page) => void }): ReactElement {
  const t = useT();
  return <li data-step={step.id} data-state={step.state}>
    <span className="first-steps-mark" aria-hidden="true">{MARK[step.state]}</span>
    <div><a href={routeHash({ page: step.page })} onClick={(event) => {
      if (event.ctrlKey || event.metaKey || event.shiftKey) return;
      event.preventDefault();
      onOpen(step.page);
    }}>{t(step.label)}</a> <small>{t(STATE_LABEL[step.state])}</small>
      {step.state !== "done" && <p className="control-muted">{t(step.detail)}</p>}</div>
  </li>;
}
