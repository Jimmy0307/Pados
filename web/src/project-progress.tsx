// SPDX-License-Identifier: AGPL-3.0-only
// The progress of one project: its goals with their tasks, counted by the server from the task states. A goal opens its page.
import type { ReactElement } from "react";
import type { OpenItem } from "./item-links";
import { useT } from "./i18n";
import { projectProgress } from "./planning-api";
import { useLoad } from "./product-load";
import { Empty, Failed, Loading, Section } from "./product-ui";
import { statusText } from "./status-label";
import { ProgressBar, ProjectFacts } from "./today-projects";
import type { Access } from "./work-ui";

type ProjectGoalsProps = Access & { projectId: string; onOpenGoal: OpenItem; onGoals: () => void };

export function ProjectGoals({ auth, onSessionLost, projectId, onOpenGoal, onGoals }: ProjectGoalsProps): ReactElement {
  const t = useT();
  const found = useLoad(() => projectProgress(auth, projectId), [auth, projectId], onSessionLost);
  const { project, goals = [] } = found.data ?? {};
  return <Section title={t("project.openGoals")} testId="project-progress">
    {found.loading && !found.data && <Loading />}
    {Boolean(found.error) && <Failed error={found.error} onRetry={found.reload} />}
    {project && <div className="project-progress"><ProgressBar name={project.name} done={project.tasks_done} total={project.tasks_total} /><span className="today-item"><ProjectFacts project={project} /></span></div>}
    {project && !goals.length && <Empty messageKey="project.openGoals.empty" />}
    <ul className="product-doc-list">{goals.map((goal) => <li key={goal.id}><span className="today-item"><button className="link-button work-open" type="button" onClick={() => onOpenGoal(projectId, goal.id)}>{goal.objective}</button>
      <small>{[statusText(t, goal.status), goal.due_date ? t("planning.dueOn", { date: goal.due_date }) : ""].filter(Boolean).join(" · ")}</small></span>
      <ProgressBar name={goal.objective} done={goal.done} total={goal.total} /></li>)}</ul>
    <div className="product-actions"><button className="control-button" type="button" onClick={onGoals}>{t("project.openGoalsPage")}</button></div>
  </Section>;
}
