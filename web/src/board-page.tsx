// SPDX-License-Identifier: AGPL-3.0-only
// 看板 (Board): the tasks of a project in columns, one for each state the server works out. Dragging a card, or choosing in
// its "move to" list, sends the same task report as the task page, and only where the server offers it. Every other move
// is answered with the reason. The card then stands where the server says, never where it was dropped.
import { useMemo, useState, type DragEvent, type ReactElement } from "react";
import { hasControlAuth } from "./control-auth";
import { useT } from "./i18n";
import type { OpenItem } from "./item-links";
import { columnsOf, waitNames } from "./planning";
import { planningPage } from "./planning-api";
import { DueMark, PriorityMark } from "./planning-fields";
import type { Card, PlanningPage } from "./planning-types";
import { listProjects } from "./product-api";
import { useLoad } from "./product-load";
import { Disabled, Loading } from "./product-ui";
import { goalClient } from "./work-api";
import type { TaskState } from "./work-types";
import { codeText, PageTitle, ProjectSelect, useAction, WorkFailed, type Access } from "./work-ui";

export type PlanningPageProps = Access & { selected: string | null; onSelect: (projectId: string) => void; onOpenGoal: OpenItem };
const FIRST = 30;

export function BoardPage({ auth, onSessionLost, selected, onSelect, onOpenGoal }: PlanningPageProps): ReactElement {
  const t = useT();
  const allowed = hasControlAuth(auth);
  const projects = useLoad(allowed ? () => listProjects(auth) : null, [auth, allowed], onSessionLost);
  const list = projects.data?.projects ?? [];
  const projectId = list.some((row) => row.id === selected) ? selected : list[0]?.id ?? null;
  const page = useLoad(projectId ? () => planningPage(auth, projectId) : null, [auth, projectId], onSessionLost, { keep: true });
  if (!allowed) return <Disabled reason={t("auth.required")} />;
  const failure = projects.error ?? page.error;
  return <>
    <PageTitle title="board.title" detail="board.detail" onRefresh={page.reload} />
    {(projects.loading || page.loading) && !page.data && <Loading />}
    {Boolean(failure) && <WorkFailed error={failure} onRetry={() => { projects.reload(); page.reload(); }} />}
    {projects.data && !list.length && <Disabled reason={t("map.noProjects")} />}
    {projectId && <ProjectSelect projects={list} value={projectId} onChange={onSelect} />}
    {page.data && page.data.project.id === projectId && <Board key={projectId} page={page.data} auth={auth} onSessionLost={onSessionLost} onReload={page.reload} onOpenGoal={onOpenGoal} />}
  </>;
}

type Answer = { text: string; refused: boolean };
type BoardProps = Access & { page: PlanningPage; onReload: () => void; onOpenGoal: OpenItem };

function Board({ page, auth, onSessionLost, onReload, onOpenGoal }: BoardProps): ReactElement {
  const t = useT();
  const action = useAction(onSessionLost);
  const [goalId, setGoalId] = useState<string | null>(null);
  const [dragged, setDragged] = useState<Card | null>(null);
  const [answer, setAnswer] = useState<Answer | null>(null);
  const columns = useMemo(() => columnsOf(page, goalId), [page, goalId]);
  const move = async (card: Card, target: TaskState): Promise<void> => {
    if (action.busy || target === card.state) return;
    const offered = card.moves[target];
    const names = { title: card.title, column: t(`task.state.${target}`) };
    if (!offered?.action) { setAnswer({ refused: true, text: `${t("board.refused", names)} ${codeText(t, "board.reason", offered?.reason ?? "")}` }); return; }
    const done = offered.action === "REPORT_DONE";
    const sent = await action.run(async () => { await goalClient(auth, page.project.id, card.goal_id).reportTask(card.id, done, card.revision); });
    setAnswer(sent ? { refused: false, text: t(done ? "board.reported" : "board.withdrawn", names) } : null);
    if (sent) onReload();
  };
  return <>
    <label className="work-field work-project">{t("goal.objective")}<select className="control-input" name="board-goal" value={goalId ?? ""} onChange={(event) => setGoalId(event.target.value || null)}>
      <option value="">{t("board.allGoals")}</option>{page.goals.map((goal) => <option key={goal.id} value={goal.id}>{goal.objective}</option>)}</select></label>
    <p className="control-muted">{t("board.keys")}</p>
    {page.truncated && <p className="work-note">{t("planning.truncated")}</p>}
    <div role="status" aria-live="polite" data-testid="board-answer">{answer && <p className={answer.refused ? "work-note" : "control-muted"}>{answer.text}</p>}</div>
    {Boolean(action.error) && <WorkFailed error={action.error} onRetry={() => { action.clear(); onReload(); }} />}
    <div className="board" data-testid="board">{columns.map((column) => <BoardColumn key={column.state} state={column.state} cards={column.cards} page={page} dragged={dragged} busy={action.busy} onDrag={setDragged}
      onMove={(card, target) => void move(card, target)} onOpenGoal={onOpenGoal} />)}</div>
  </>;
}

type ColumnProps = { state: TaskState; cards: readonly Card[]; page: PlanningPage; dragged: Card | null; busy: boolean; onDrag: (card: Card | null) => void; onMove: (card: Card, target: TaskState) => void; onOpenGoal: OpenItem };

function BoardColumn({ state, cards, page, dragged, busy, onDrag, onMove, onOpenGoal }: ColumnProps): ReactElement {
  const t = useT();
  const [all, setAll] = useState(false);
  const shown = all ? cards : cards.slice(0, FIRST);
  const offered = dragged && dragged.state !== state ? dragged.moves[state] : undefined;
  const mark = offered ? (offered.action ? " board-column-open" : " board-column-shut") : "";
  const drop = (event: DragEvent): void => { event.preventDefault(); if (dragged) onMove(dragged, state); onDrag(null); };
  return <section className={`board-column${mark}`} data-column={state} aria-label={t("board.column", { column: t(`task.state.${state}`), count: cards.length })} onDragOver={(event) => { if (dragged) event.preventDefault(); }} onDrop={drop}>
    <h2><span className={`work-chip work-chip-${state.toLowerCase()}`}>{t(`task.state.${state}`)}</span> <small className="control-muted">{cards.length}</small></h2>
    <p className="control-muted board-hint">{t(`board.hint.${state}`)}</p>
    <ul>{shown.map((card) => <BoardCard key={card.id} card={card} page={page} busy={busy} onDrag={onDrag} onMove={onMove} onOpenGoal={onOpenGoal} />)}</ul>
    {cards.length > shown.length && <button className="control-button" type="button" onClick={() => setAll(true)}>{t("board.more", { count: cards.length - shown.length })}</button>}
  </section>;
}

type CardProps = Pick<ColumnProps, "page" | "busy" | "onDrag" | "onMove" | "onOpenGoal"> & { card: Card };

function BoardCard({ card, page, busy, onDrag, onMove, onOpenGoal }: CardProps): ReactElement {
  const t = useT();
  const goal = page.goals.find((row) => row.id === card.goal_id);
  const milestone = page.milestones.find((row) => row.id === card.milestone_id);
  const titles = new Map(goal?.tasks.map((row) => [row.id, row.title]));
  const waits = card.state === "BLOCKED" ? waitNames(page, { id: card.id, depends_on: card.waiting_for }, titles) : [];
  const inherited = card.state === "BLOCKED" && waits.length === 0 && card.waiting_outside.length > 0;
  return <li className="board-card" draggable={!busy} data-card={card.title} onDragStart={(event) => { event.dataTransfer.setData("text/plain", card.title); event.dataTransfer.effectAllowed = "move"; onDrag(card); }} onDragEnd={() => onDrag(null)}>
    <button className="link-button work-open" type="button" onClick={() => onOpenGoal(page.project.id, card.goal_id, card.id)}>{card.title}</button>
    <small className="control-muted">{goal?.objective}</small>
    <div className="board-marks"><PriorityMark priority={card.priority} /><DueMark due={card.due_date} state={card.state} />{milestone && <span className="due-mark">◆ {milestone.title}</span>}{card.owner_label && <span className="due-mark">{card.owner_label}</span>}</div>
    {card.subtasks > 0 && <small>{t("tasks.progress", { done: card.subtasks_done, total: card.subtasks })}</small>}
    {waits.length > 0 && <small>{t("task.waitingFor", { names: waits })}</small>}
    {inherited && <small>{t("board.waitsWithGoal")}</small>}
    <select className="control-input board-move" name="card-move" value="" disabled={busy} aria-label={t("board.moveNamed", { title: card.title })} onChange={(event) => onMove(card, event.target.value as TaskState)}>
      <option value="">{t("board.move")}</option>{page.states.filter((state) => state !== card.state).map((state) => <option key={state} value={state}>{t(card.moves[state]?.action ? "board.moveTo" : "board.moveShut", { column: t(`task.state.${state}`) })}</option>)}</select>
  </li>;
}
