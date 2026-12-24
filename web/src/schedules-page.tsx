// SPDX-License-Identifier: AGPL-3.0-only
// 排程 (Schedules): work that is asked for again at a time or for a new document version. A schedule only asks; every
// request needs its own approval, which is given on the request, decisions or approvals page as always.
import { type ReactElement } from "react";
import { hasControlAuth } from "./control-auth";
import { useT } from "./i18n";
import { useRefresh } from "./monitor-page";
import { listProjects } from "./product-api";
import { useLoad } from "./product-load";
import { Disabled, Empty, Loading, Section } from "./product-ui";
import { NewSchedule } from "./schedule-form";
import { RunnerNote, ScheduleCard, type OpenWork } from "./schedule-view";
import { changeSchedule, createSchedule, projectSchedules } from "./schedules-api";
import { listKinds } from "./work-kinds";
import { PageTitle, ProjectSelect, useAction, WorkFailed, type Access } from "./work-ui";

type SchedulesPageProps = Access & OpenWork & { selected: string | null; onSelect: (projectId: string) => void };

export function SchedulesPage({ auth, onSessionLost, selected, onSelect, onOpenRequest, onOpenRun }: SchedulesPageProps): ReactElement {
  const t = useT();
  const allowed = hasControlAuth(auth);
  const projects = useLoad(allowed ? () => listProjects(auth) : null, [auth, allowed], onSessionLost);
  const list = projects.data?.projects ?? [];
  const projectId = list.some((row) => row.id === selected) ? selected : list[0]?.id ?? null;
  if (!allowed) return <Disabled reason={t("auth.required")} />;
  return <>
    <PageTitle title="schedule.title" detail="schedule.detail" onRefresh={projects.reload} />
    {projects.loading && !projects.data && <Loading />}
    {Boolean(projects.error) && <WorkFailed error={projects.error} onRetry={projects.reload} />}
    {projects.data && !list.length && <Disabled reason={t("map.noProjects")} />}
    {projectId && <ProjectSelect projects={list} value={projectId} onChange={onSelect} />}
    {projectId && <Schedules key={projectId} auth={auth} onSessionLost={onSessionLost} projectId={projectId} onOpenRequest={onOpenRequest} onOpenRun={onOpenRun} />}
    <Section title={t("schedule.how")} testId="schedule-how"><ul>{(["asks", "waits", "one", "off"] as const).map((part) => <li key={part}>{t(`schedule.how.${part}`)}</li>)}</ul></Section>
  </>;
}

function Schedules({ auth, onSessionLost, projectId, ...open }: Access & OpenWork & { projectId: string }): ReactElement {
  const t = useT();
  const action = useAction(onSessionLost);
  const found = useLoad(() => projectSchedules(auth, projectId), [auth, projectId], onSessionLost, { keep: true });
  const kinds = useLoad(() => listKinds(auth, projectId), [auth, projectId], onSessionLost);
  useRefresh(found.reload, !found.error && !found.loading && !action.busy);
  const items = found.data?.schedules ?? [];
  const act = (work: () => Promise<unknown>): Promise<boolean> => action.run(async () => { await work(); found.reload(); });
  return <>
    <Section title={t("schedule.list", { count: items.length })} testId="schedule-list">
      {found.loading && !found.data && <Loading />}
      {Boolean(found.error) && <WorkFailed error={found.error} onRetry={found.reload} />}
      {found.data && <RunnerNote runner={found.data.runner} />}
      {found.data && !items.length && <Empty messageKey="schedule.empty" />}
      {items.map((item) => <ScheduleCard key={item.id} item={item} busy={action.busy} onChange={(one, verb) => void act(() => changeSchedule(auth, one, verb))} {...open} />)}
    </Section>
    <Section title={t("schedule.new")} testId="schedule-new">
      {Boolean(kinds.error) && <WorkFailed error={kinds.error} onRetry={kinds.reload} />}
      {kinds.data && <NewSchedule auth={auth} projectId={projectId} kinds={kinds.data.kinds} busy={action.busy} onCreate={(body, key) => act(() => createSchedule(auth, projectId, body, key))} />}
      {Boolean(action.error) && <WorkFailed error={action.error} onRetry={() => { action.clear(); found.reload(); }} />}
    </Section>
  </>;
}
