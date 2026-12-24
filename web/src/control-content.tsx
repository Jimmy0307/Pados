// SPDX-License-Identifier: AGPL-3.0-only
// Which element shows a page. The table is typed by the page ids of navigation.ts: a page without an element does not compile.
import { useState, type ReactElement } from "react";
import { BoardPage } from "./board-page";
import { ChatPage } from "./chat-page";
import { CorpusOperator } from "./corpus-operator";
import { DecisionsPage } from "./decisions-page";
import { DevicesPage } from "./devices-page";
import { ExtensionsPage } from "./extensions-page";
import { FactoryPage } from "./factory-page";
import { GoalsPage } from "./goals-page";
import { IdentityPage, type Identity } from "./identity-panel";
import { useT } from "./i18n";
import { IntegrationsPage } from "./integrations-page";
import { KnowledgePage } from "./knowledge-page";
import { MemoryPage } from "./memory-page";
import { ModelsPage } from "./models-page";
import { MonitorPage } from "./monitor-page";
import type { Page } from "./navigation";
import { OperationsPage } from "./operations-page";
import {
  ActivityPage, ApprovalsSurface, DashboardPage, DatabasePage, DecisionInboxPage, MissionControlPage,
  RegisteredProjectsPage, SystemPage, type WriteAccess,
} from "./overview-pages";
import { Header } from "./overview-parts";
import { ProjectsPage } from "./product-projects";
import { WorkPage, type ShownWork } from "./product-work";
import { ProvidersPage } from "./providers-page";
import { RecoveryPage } from "./recovery-page";
import { ResourcesPage } from "./resources-page";
import type { Route } from "./router";
import { ResearchPage } from "./research-page";
import { SchedulesPage } from "./schedules-page";
import { SearchPage } from "./search-page";
import { SettingsPage } from "./settings-page";
import { TimelinePage } from "./timeline-page";
import { TodayPage } from "./today-page";
import { UsagePage } from "./usage-page";
import type { Go } from "./use-route";
import { VaultPage } from "./vault-page";
import { EMPTY_MEMORY, type MapMemory } from "./work-map";
import { WorkMapPage } from "./work-map-page";

export type WorkDraft = { title: string; text: string };
export type PageProps = {
  access: WriteAccess; route: Route; visit: number; go: Go; draft: WorkDraft | null;
  openWork: (project: string, run?: string, draft?: WorkDraft) => void;
  openRequest: (project: string, request: string) => void;
  openGoal: (project: string, goal: string, task?: string) => void;
  review: (approval: string) => void;
};
type ContentProps = PageProps & { identity: Identity; controlValue: string; onControlValue: (value: string) => void };

function Goals({ access, route, go, openWork }: PageProps): ReactElement {
  const target = { projectId: route.project ?? null, goalId: route.goal ?? null, taskId: route.task ?? null };
  return <GoalsPage auth={access.auth} onSessionLost={access.onSessionLost} target={target} onOpenRun={openWork}
    onTarget={(next) => { go({ page: "goals", project: next.projectId ?? undefined, goal: next.goalId ?? undefined, task: next.taskId ?? undefined }, { replace: next.goalId !== null && next.goalId === target.goalId }); }} />;
}

function Work({ access, route, visit, go, draft, openGoal }: PageProps): ReactElement {
  // The request or run that the page itself opened is written into the address, so that a reload shows it again.
  const onShown = ({ run, request, project }: ShownWork): void => { go({ page: "workloop", project: project ?? route.project, run, request }, { replace: true, force: true }); };
  return <WorkPage key={visit} auth={access.auth} onSessionLost={access.onSessionLost} initialProjectId={route.project ?? null} resumeLoopId={route.run ?? null} resumeRequestId={route.request ?? null} initialDraft={draft}
    pairingOffered={access.pairingOffered} onShown={onShown} onOpenProject={(project) => { go({ page: "product", project }); }} onOpenGoal={openGoal} />;
}

function WorkMap({ access, route, go, openWork, openRequest, review, openGoal, memory, onMemory }: PageProps & { memory: MapMemory; onMemory: (memory: MapMemory) => void }): ReactElement {
  const shown = route.project && route.project !== memory.projectId ? { ...memory, projectId: route.project } : memory;
  const remember = (next: MapMemory): void => {
    if (next.projectId !== shown.projectId && !go({ page: "workmap", project: next.projectId ?? undefined })) return;
    onMemory(next);
  };
  return <WorkMapPage auth={access.auth} onSessionLost={access.onSessionLost} memory={shown} onMemory={remember} onOpenWork={openWork} onOpenRequest={openRequest} onOpenApproval={review} onOpenGoal={openGoal} />;
}

export function PageContent(props: ContentProps): ReactElement {
  const t = useT();
  const { access, route, go, openWork, openRequest, openGoal, review, identity, controlValue, onControlValue } = props;
  // 工作心智圖: expanded nodes, the selection and the view mode live in page memory for this visit only.
  const [map, setMap] = useState<MapMemory>(EMPTY_MEMORY);
  const shared = { auth: access.auth, onSessionLost: access.onSessionLost };
  const openProject = (project: string, document?: string): void => { go({ page: "product", project, document }); };
  const openMemory = (project: string, memory: string): void => { go({ page: "memory", project, memory }); };
  const page = (next: Page) => (): void => { go({ page: next }); };
  const pages: Record<Page, () => ReactElement> = {
    today: () => <TodayPage {...shared} onOpenGoal={openGoal} onOpenRun={openWork} onDecisions={page("decisions")} onSchedules={page("schedules")} onOpenRequest={openRequest} onOpenProject={(project) => openProject(project)} />,
    schedules: () => <SchedulesPage {...shared} selected={route.project ?? null} onSelect={(project) => { go({ page: "schedules", project }); }} onOpenRequest={openRequest} onOpenRun={openWork} />,
    research: () => <ResearchPage {...shared} selected={route.project ?? null} goalId={route.goal ?? null} onSelect={(project, goal) => { go({ page: "research", project, goal }); }} onOpenRequest={openRequest} onOpenRun={openWork} onOpenGoal={openGoal} />,
    board: () => <BoardPage {...shared} selected={route.project ?? null} onSelect={(project) => { go({ page: "board", project }); }} onOpenGoal={openGoal} />,
    timeline: () => <TimelinePage {...shared} selected={route.project ?? null} onSelect={(project) => { go({ page: "timeline", project }); }} onOpenGoal={openGoal} />,
    search: () => <SearchPage {...shared} words={route.q ?? ""} project={route.project ?? null} visit={props.visit} onSearch={(q, project) => { go({ page: "search", q, project: project ?? undefined }); }}
      onOpenGoal={openGoal} onOpenRun={openWork} onOpenProject={openProject} onOpenKnowledge={(project, document) => { go({ page: "knowledge", project, document }); }} onOpenMemory={openMemory} />,
    goals: () => <Goals {...props} />,
    product: () => <ProjectsPage {...shared} selected={route.project ?? null} onSelect={(project) => { go({ page: "product", project: project ?? undefined }); }} document={route.document ?? null} onDocument={(document) => { go({ page: "product", project: route.project, document: document ?? undefined }, { replace: true, force: true }); }}
      onOpenWork={openWork} onOpenRequest={openRequest} onOpenGoal={openGoal} onGoals={(project) => { go({ page: "goals", project }); }} />,
    workmap: () => <WorkMap {...props} memory={map} onMemory={setMap} />,
    decisions: () => <DecisionsPage {...shared} onOpenGoal={openGoal} onReview={review} onRecovery={page("recovery")} onOpenRequest={openRequest} onOpenRun={openWork} onOpenMemory={openMemory} onOpenFactory={(run) => { go({ page: "factory", run }); }} />,
    workloop: () => <Work {...props} />,
    monitor: () => <MonitorPage {...shared} onSchedules={page("schedules")} onOpenRequest={openRequest} onOpenRun={openWork} onOpenGoal={openGoal} />,
    factory: () => <FactoryPage {...shared} target={{ run: route.run, draft: route.draft }} onTarget={(target) => { go({ page: "factory", ...target }); }} />,
    recovery: () => <RecoveryPage {...shared} onOpenRun={openWork} onOpenGoal={openGoal} onNewRequest={(project) => openWork(project)} onOpenRequest={openRequest} />,
    chat: () => <ChatPage {...shared} visit={props.visit} target={{ projectId: route.project ?? null, conversationId: route.conversation ?? null }}
      onTarget={(next, how) => { go({ page: "chat", project: next.projectId ?? undefined, conversation: next.conversationId ?? undefined }, { replace: how === "STARTED", force: how !== "CHOSEN" }); }} onOpenWork={openWork} onOpenModels={page("models")} />,
    knowledge: () => <KnowledgePage {...shared} selected={route.project ?? null} onSelect={(project) => { go({ page: "knowledge", project: project ?? undefined }); }}
      document={route.document ?? null} onDocument={(document) => { go({ page: "knowledge", project: route.project, document: document ?? undefined }, { replace: true, force: true }); }} />,
    memory: () => <MemoryPage {...shared} selected={route.project ?? null} onSelect={(project) => { go({ page: "memory", project }); }} target={{ memoryId: route.memory ?? null, words: route.q ?? "" }}
      onTarget={(project, next, saved) => { go({ page: "memory", project, memory: next.memoryId ?? undefined, q: next.words || undefined }, { force: saved }); }} />,
    obsidian: () => <VaultPage {...shared} selected={route.project ?? null} onSelect={(project) => { go({ page: "obsidian", project }); }} />,
    providers: () => <ProvidersPage {...shared} />,
    models: () => <ModelsPage {...shared} />,
    devices: () => <DevicesPage {...shared} />,
    usage: () => <UsagePage {...shared} />,
    settings: () => <SettingsPage {...shared} onPage={(next) => { go({ page: next }); }} />,
    identity: () => <><Header title={t("device.title")} detail={t("device.detail")} /><IdentityPage identity={identity} auth={access.auth} controlValue={controlValue} onControlValue={onControlValue} /></>,
    integrations: () => <IntegrationsPage {...shared} onOpenModels={page("providers")} />,
    extensions: () => <ExtensionsPage {...shared} onOpenApproval={review} />,
    operations: () => <OperationsPage {...shared} />,
    resources: () => <ResourcesPage {...shared} />,
    mission: () => <MissionControlPage />,
    dashboard: () => <DashboardPage />,
    runs: () => <ActivityPage />,
    system: () => <SystemPage />,
    inbox: () => <DecisionInboxPage onReview={review} />,
    approvals: () => <ApprovalsSurface access={access} focus={route.approval ?? null} links={{ onOpenGoal: openGoal, onOpenRequest: openRequest, onOpenRun: openWork }} />,
    projects: () => <RegisteredProjectsPage onOpenProject={(project) => openProject(project)} />,
    database: () => <DatabasePage />,
    corpus: () => <CorpusOperator auth={access.auth} loadingSession={identity.view.phase === "loading"} onPair={page("identity")} onOpenKnowledge={page("knowledge")} />,
  };
  return pages[route.page]();
}
