// SPDX-License-Identifier: AGPL-3.0-only
// What the Remote console says after an action. An action whose answer was lost is never called done: once the Home Base
// answers again, the notice names the state the Home Base reports now, not the one that was asked for.
import type { MessageKey } from "./i18n";
import { message, type Message } from "./i18n/message";
import { describeRemoteFailure, outcomeDone, outcomeText, runsOf, type AttentionProjection, type RemoteRun, type WorkMapProjection } from "./remote-api";
import { runStatusText } from "./remote-work";

/** ``done``: the Home Base answered that it did what was asked. */
export type Notice = { text: Message; done: boolean };

/** An action whose answer did not arrive: about a run, or about a task that was sent. */
export type Unanswered = { label: MessageKey; run?: RemoteRun; task?: { project: string; words: string } };

export const plain = (text: Message): Notice => ({ text, done: true });

export function answered(label: MessageKey, outcome: string): Notice {
  return { done: outcomeDone(outcome), text: message((t) => t("remote.notice.outcome", { action: t(label), outcome: outcomeText(outcome, t) })) };
}

export function failed(label: MessageKey, error: unknown): Notice {
  return { done: false, text: message((t) => t("remote.notice.outcome", { action: t(label), outcome: describeRemoteFailure(error, t) })) };
}

/** What the lists of the Home Base say now about an action whose answer was lost. */
export function settled(lost: Unanswered, attention: AttentionProjection, workMap: WorkMapProjection): Notice {
  const { label, run, task } = lost;
  if (task) {
    const words = task.words.trim();
    const there = workMap.tasks.filter((item) => item.project_id === task.project);
    const arrived = there.some((item) => item.original_intent?.trim() === words);
    const hidden = there.some((item) => item.original_intent === null);  // it could be any of these
    return { done: false, text: message((t) => t(arrived ? "remote.notice.taskArrived" : hidden ? "remote.notice.taskUnknown" : "remote.notice.taskNotSeen")) };
  }
  const now = runsOf(attention).find((item) => item.run_id === run?.run_id);
  return { done: false, text: message((t) => {
    const state = now ? runStatusText(t, now.status || now.bucket) : t("remote.notice.notListed");
    return t("remote.notice.settled", { action: t(label), title: run?.goal || t("remote.run.withheld"), state });
  }) };
}
