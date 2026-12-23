// SPDX-License-Identifier: AGPL-3.0-only
// The links of a goal, or of one task, to goals and tasks elsewhere. An item of a project with a higher classification
// is shown without its name; the server does not send it.
import { useState, type ReactElement } from "react";
import type { ControlAuth } from "./control-auth";
import { useT } from "./i18n";
import { linkName } from "./planning";
import { addLink, removeLink } from "./planning-api";
import type { ItemLink, LinkRelation, LinkTarget } from "./planning-types";
import { DueMark } from "./planning-fields";
import { listProjects } from "./product-api";
import { useLoad } from "./product-load";
import { Loading } from "./product-ui";
import { goalMap } from "./work-api";
import type { GoalPage } from "./work-types";
import { useAction, WorkFailed } from "./work-ui";

export type OpenItem = (projectId: string, goalId: string, taskId?: string) => void;
type ItemLinksProps = {
  auth: ControlAuth; projectId: string; goalId: string; taskId: string | null; links: readonly ItemLink[]; locked: boolean; onPage: (page: GoalPage) => void; onOpen: OpenItem; onSessionLost?: (error: unknown) => void;
};

export function ItemLinks({ auth, projectId, goalId, taskId, links, locked, onPage, onOpen, onSessionLost }: ItemLinksProps): ReactElement {
  const t = useT();
  const action = useAction(onSessionLost);
  const [adding, setAdding] = useState(false);
  const own = links.filter((link) => link.own_goal_id === goalId && link.own_task_id === taskId);
  const remove = (link: ItemLink): void => { void action.run(async () => { onPage(await removeLink(auth, projectId, goalId, link.id)); }); };
  const add = async (target: LinkTarget): Promise<void> => { if (await action.run(async () => { onPage(await addLink(auth, projectId, goalId, target)); })) setAdding(false); };
  return <div data-testid={taskId ? "task-links" : "goal-links"}><h3>{t(taskId ? "links.task" : "links.goal")}</h3>
    {own.length === 0 && <p className="control-muted">{t("links.none")}</p>}
    <ul className="product-doc-list">{own.map((link) => <li key={link.id}><LinkText link={link} onOpen={onOpen} />
      {!locked && <button className="control-button" type="button" disabled={action.busy} aria-label={t("links.removeNamed", { title: linkName(link) })} onClick={() => remove(link)}>{t("links.remove")}</button>}</li>)}</ul>
    {Boolean(action.error) && <WorkFailed error={action.error} />}
    {!locked && !adding && <button className="control-button" type="button" onClick={() => { action.clear(); setAdding(true); }}>{t("links.add")}</button>}
    {adding && <LinkForm auth={auth} projectId={projectId} goalId={goalId} taskId={taskId} busy={action.busy} onAdd={(target) => void add(target)} onCancel={() => setAdding(false)} onSessionLost={onSessionLost} />}
  </div>;
}

function LinkText({ link, onOpen }: { link: ItemLink; onOpen: OpenItem }): ReactElement {
  const t = useT();
  const kind = link.relation === "RELATED_TO" ? "links.related" : link.direction === "OUT" ? "links.waitsFor" : "links.neededBy";
  const { project_id: project, goal_id: goal } = link;
  return <span className="link-text"><small className="control-muted">{t(kind)}</small>{" "}
    {link.withheld || !project || !goal ? <span title={t("links.withheld")}>{linkName(link)} <small className="control-muted">{t("links.withheld")}</small></span>
      : <button className="link-button work-open" type="button" onClick={() => onOpen(project, goal, link.task_id ?? undefined)}>{linkName(link)}</button>}{" "}
    <small className={link.finished ? "work-chip work-chip-done" : link.gone ? "work-chip work-chip-failed" : "work-chip"}>{t(link.finished ? "links.finished" : link.gone ? "links.gone" : "links.open")}</small>{" "}
    <DueMark due={link.due_date} state={link.finished ? "DONE" : "OPEN"} /></span>;
}

type LinkFormProps = { auth: ControlAuth; projectId: string; goalId: string; taskId: string | null; busy: boolean; onAdd: (target: LinkTarget) => void; onCancel: () => void; onSessionLost?: (error: unknown) => void };

function LinkForm({ auth, projectId, goalId, taskId, busy, onAdd, onCancel, onSessionLost }: LinkFormProps): ReactElement {
  const t = useT();
  const [relation, setRelation] = useState<LinkRelation>("DEPENDS_ON");
  const [chosen, setChosen] = useState({ project: "", goal: "", task: "" });
  const projects = useLoad(() => listProjects(auth), [auth], onSessionLost);
  const map = useLoad(chosen.project ? () => goalMap(auth, chosen.project) : null, [auth, chosen.project], onSessionLost);
  const goals = (map.data?.project_id === chosen.project ? map.data.goals : []).filter((goal) => goal.id !== goalId);
  const tasks = goals.find((goal) => goal.id === chosen.goal)?.tasks ?? [];
  const failure = projects.error ?? map.error;
  return <div className="work-item" data-testid="link-form" role="group" aria-label={t("links.add")}>
    <label className="work-field">{t("links.kind")}<select className="control-input" name="link-relation" value={relation} onChange={(event) => setRelation(event.target.value === "RELATED_TO" ? "RELATED_TO" : "DEPENDS_ON")}>
      <option value="DEPENDS_ON">{t("links.kind.DEPENDS_ON")}</option><option value="RELATED_TO">{t("links.kind.RELATED_TO")}</option></select>
      <small className="control-muted">{t(relation === "DEPENDS_ON" ? "links.kind.hint.DEPENDS_ON" : "links.kind.hint.RELATED_TO")}</small></label>
    <label className="work-field">{t("map.project")}<select className="control-input" name="link-project" value={chosen.project} onChange={(event) => setChosen({ project: event.target.value, goal: "", task: "" })}>
      <option value="">{t("links.choose")}</option>{(projects.data?.projects ?? []).map((row) => <option key={row.id} value={row.id}>{row.name}{row.id === projectId ? ` (${t("links.thisProject")})` : ""}</option>)}</select></label>
    <label className="work-field">{t("goal.objective")}<select className="control-input" name="link-goal" disabled={!goals.length} value={chosen.goal} onChange={(event) => setChosen({ ...chosen, goal: event.target.value, task: "" })}>
      <option value="">{t(map.data && !goals.length ? "links.noGoals" : "links.choose")}</option>{goals.map((goal) => <option key={goal.id} value={goal.id}>{goal.objective}</option>)}</select></label>
    <label className="work-field">{t("task.panel")}<select className="control-input" name="link-task" disabled={!chosen.goal} value={chosen.task} onChange={(event) => setChosen({ ...chosen, task: event.target.value })}>
      <option value="">{t("links.wholeGoal")}</option>{tasks.map((task) => <option key={task.id} value={task.id}>{task.title}</option>)}</select></label>
    {(projects.loading || map.loading) && <Loading />}
    {Boolean(failure) && <WorkFailed error={failure} onRetry={() => { projects.reload(); map.reload(); }} />}
    <div className="product-actions"><button className="control-button product-primary" type="button" disabled={busy || !chosen.goal}
      onClick={() => onAdd({ relation, task_id: taskId, to_project_id: chosen.project, to_goal_id: chosen.goal, to_task_id: chosen.task || null })}>{t("links.save")}</button>
      <button className="control-button" type="button" onClick={onCancel}>{t("work.cancel")}</button></div>
  </div>;
}
