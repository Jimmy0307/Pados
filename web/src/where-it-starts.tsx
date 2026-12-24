// SPDX-License-Identifier: AGPL-3.0-only
// After an approval: approving starts nothing, so this says so and opens the page where the approved work is started.
import type { ReactElement } from "react";
import type { ControlAuth } from "./control-auth";
import { useT } from "./i18n";
import type { OpenItem } from "./item-links";
import { useLoad } from "./product-load";
import { requestRun } from "./work-kinds";
import { WorkFailed } from "./work-ui";

export type StartLinks = { onOpenGoal: OpenItem; onOpenRequest: (projectId: string, requestId: string) => void; onOpenRun: (projectId: string, loopId: string) => void };
type Props = StartLinks & { auth: ControlAuth; projectId: string; requestId: string; onSessionLost?: (error: unknown) => void };

export function WhereItStarts({ auth, projectId, requestId, onOpenGoal, onOpenRequest, onOpenRun, onSessionLost }: Props): ReactElement | null {
  const t = useT();
  const found = useLoad(() => requestRun(auth, requestId), [auth, requestId], onSessionLost);
  if (found.error) return <WorkFailed error={found.error} onRetry={found.reload} />;
  const run = found.data?.run;
  if (!run) return null;
  const { goal_id: goalId, loop_id: loopId } = run;
  const started = Boolean(loopId) && run.loop_status !== "READY";
  const open = (): void => { if (started && loopId) onOpenRun(projectId, loopId); else if (goalId) onOpenGoal(projectId, goalId); else onOpenRequest(projectId, requestId); };
  return <div className="work-note" data-testid="where-it-starts"><p>{t(started ? "starts.running" : goalId ? "starts.goal" : "starts.request")}</p>
    <button className="control-button product-primary" type="button" onClick={open}>{t(started ? "map.openRun" : goalId ? "starts.openGoal" : "starts.openRequest")}</button></div>;
}
