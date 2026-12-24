// SPDX-License-Identifier: AGPL-3.0-only
// 工作需求 → 執行: a request in plain words with the kind of work and its typed inputs, stored on the server together with
// the approval it asks for; then the request (request-panel.tsx) and its run (run-panel.tsx), each opened by its id. This
// page never shows a result as accepted unless the backend recorded that decision.
import { useContext, useEffect, useRef, useState, type FormEvent, type ReactElement } from "react";
import { missingAuthText } from "./control-actions";
import { hasControlAuth, type ControlAuth } from "./control-auth";
import { isSessionLost } from "./identity";
import { LocaleContext, useT } from "./i18n";
import { KindFields, KindSelect } from "./kind-form";
import { listProjects } from "./product-api";
import { canMakePlan, RequestKeys } from "./product-flow";
import { useLoad } from "./product-load";
import { Blocked, Disabled, Failed, Loading, Section } from "./product-ui";
import { RequestPanel } from "./request-panel";
import { RunPanel } from "./run-panel";
import { askForWork, CHECK_KIND, documentsOf, emptyInputs, inputsReady, labelText, listKinds, openDraftOf, requestRun, sentInputs, SUMMARY_KIND, type KindInputs } from "./work-kinds";
import type { RequestRun } from "./work-types";
import { WorkFailed } from "./work-ui";

const MAX_TEXT = 1600;
type Access = { auth: ControlAuth; onSessionLost?: (error: unknown) => void };
type Draft = { projectId: string; kind: string; title: string; text: string; inputs: KindInputs };
type Stage = { kind: "compose"; notice?: "work.revised"; draftId?: string } | { kind: "request"; requestId: string } | { kind: "run"; loopId: string };

/** What the page shows now; its address follows it, so that a reload shows the same again. */
export type ShownWork = { run?: string; request?: string; project: string | null };

export type WorkPageProps = Access & {
  onShown?: (shown: ShownWork) => void;
  initialProjectId: string | null; resumeLoopId: string | null; onOpenProject: (projectId: string) => void; onOpenGoal?: (projectId: string, goalId: string) => void;
  resumeRequestId?: string | null; pairingOffered?: boolean;
  /** A title and text to start from (the Work Map's "new work request from here"); still a normal, governed request. */
  initialDraft?: { title: string; text: string } | null;
};

const firstStage = (loopId: string | null, requestId: string | null | undefined): Stage =>
  loopId ? { kind: "run", loopId } : requestId ? { kind: "request", requestId } : { kind: "compose" };

export function WorkPage({ auth, onSessionLost, initialProjectId, resumeLoopId, resumeRequestId, initialDraft, pairingOffered = false, onOpenProject, onOpenGoal, onShown }: WorkPageProps): ReactElement {
  const t = useT();
  const [stage, setStage] = useState<Stage>(() => firstStage(resumeLoopId, resumeRequestId));
  const [draft, setDraft] = useState<Draft>({ projectId: initialProjectId || "", kind: CHECK_KIND, inputs: {},
    title: (initialDraft?.title || t("work.defaultTitle")).slice(0, 300), text: (initialDraft?.text || t("work.defaultText")).slice(0, MAX_TEXT) });
  useEffect(() => { if (resumeLoopId || resumeRequestId) setStage(firstStage(resumeLoopId, resumeRequestId)); }, [resumeLoopId, resumeRequestId]);
  useEffect(() => { if (initialProjectId) setDraft((d) => ({ ...d, projectId: initialProjectId })); }, [initialProjectId]);
  const run = stage.kind === "run" ? stage.loopId : undefined, request = stage.kind === "request" ? stage.requestId : undefined;
  const reported = useRef(run ?? request);
  useEffect(() => { if (reported.current !== (run ?? request)) { reported.current = run ?? request; onShown?.({ run, request, project: draft.projectId || null }); } });
  const [lost, setLost] = useState<unknown>(null);
  const sessionLost = (error: unknown): void => { setLost(error); onSessionLost?.(error); };
  // The words typed so far stay in this page, so the person goes on after pairing again.
  if (!hasControlAuth(auth)) return <Section title={t("work.title")} testId="work-compose">{Boolean(lost) && <WorkFailed error={lost} />}<Disabled reason={t("auth.required")} />
    <button className="control-button" type="button" disabled>{missingAuthText(pairingOffered, t)}</button></Section>;
  const copy = (run: RequestRun): void => { if (run.step) setDraft({ projectId: run.project_id, kind: run.step.work_kind, title: run.title, text: run.text ?? "", inputs: run.step.inputs }); };
  const compose = (notice?: "work.revised", draftId?: string): void => setStage({ kind: "compose", notice, draftId });
  /** A task from the phone: its words, and no kind yet. The person chooses it; nothing is preselected. */
  const complete = (run: RequestRun): void => { setDraft({ projectId: run.project_id, kind: "", title: run.title, text: run.text ?? "", inputs: {} }); compose(undefined, run.id); };
  /** The same work once more: the words and inputs of the run's request, or an empty form when it cannot be read. */
  const again = async (projectId: string, requestId: string | null): Promise<void> => {
    setDraft((d) => ({ ...d, projectId }));
    const draftId = requestId ? await requestRun(auth, requestId).then(({ run }) => { copy(run); return openDraftOf(run); }).catch(() => undefined) : undefined;
    compose(undefined, draftId);
  };
  return <>
    <div className="control-heading"><div><span className="control-eyebrow">PADOS</span><h1>{t("work.title")}</h1><p>{t("work.detail")}</p></div>
      {stage.kind !== "compose" && <button className="control-button" type="button" onClick={() => compose()}>{t("work.newRequest")}</button>}</div>
    {stage.kind === "compose" && <Compose auth={auth} onSessionLost={sessionLost} draft={draft} onDraft={setDraft} notice={stage.notice} draftId={stage.draftId} onAsked={(run) => setStage({ kind: "request", requestId: run.id })} />}
    {stage.kind === "request" && <RequestPanel key={stage.requestId} auth={auth} onSessionLost={sessionLost} requestId={stage.requestId} onOpenGoal={onOpenGoal} onStarted={(loopId) => setStage({ kind: "run", loopId })}
      onRevised={(run) => { copy(run); compose("work.revised", run.draft_id ?? undefined); }} onAgain={(run) => { copy(run); compose(undefined, openDraftOf(run)); }}
      onComplete={complete} onOpen={(requestId) => setStage({ kind: "request", requestId })} />}
    {stage.kind === "run" && <RunPanel key={stage.loopId} auth={auth} onSessionLost={sessionLost} loopId={stage.loopId} onCheckAgain={(projectId, requestId) => void again(projectId, requestId)} onOpenProject={onOpenProject} />}
  </>;
}

type ComposeProps = Access & { draft: Draft; onDraft: (draft: Draft) => void; notice?: "work.revised"; draftId?: string; onAsked: (run: RequestRun) => void };

function Compose({ auth, onSessionLost, draft, onDraft, notice, draftId, onAsked }: ComposeProps): ReactElement {
  const t = useT();
  const locale = useContext(LocaleContext);
  const projects = useLoad(() => listProjects(auth), [auth], onSessionLost);
  const [keys] = useState(() => new RequestKeys("web-work"));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const kinds = useLoad(() => listKinds(auth, draft.projectId), [auth, draft.projectId], onSessionLost);
  const kind = kinds.data?.kinds.find((item) => item.id === draft.kind);
  const summary = draft.kind === SUMMARY_KIND;
  const words = summary && !Object.values(draft.inputs).some((value) => documentsOf(value).length > 0);
  /** The prefilled example belongs to one kind; words the person typed are kept. */
  function choose(next: string): void {
    const chosen = kinds.data?.kinds.find((item) => item.id === next);
    const example = (id: string) => id === CHECK_KIND ? { title: t("work.defaultTitle"), text: t("work.defaultText") }
      : { title: labelText(kinds.data?.kinds.find((item) => item.id === id)?.label, locale), text: "" };
    const before = example(draft.kind), after = example(next);
    onDraft({ ...draft, kind: next, inputs: emptyInputs(chosen), title: draft.title === before.title ? after.title : draft.title, text: draft.text === before.text ? after.text : draft.text });
  }
  async function submit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const ask = { title: draft.title, text: draft.text, work_kind: draft.kind, inputs: sentInputs(kind, draft.inputs), ...(draftId ? { draft_id: draftId } : {}) };
      const { run } = await askForWork(auth, draft.projectId, ask, keys.for(draft.projectId, ask));
      keys.done();
      onAsked(run);
    } catch (failure) {
      setError(failure);
      if (isSessionLost(failure)) onSessionLost?.(failure);
    } finally {
      setBusy(false);
    }
  }
  const list = projects.data?.projects || [];
  const tooLong = draft.text.length - MAX_TEXT;
  const ready = tooLong <= 0 && canMakePlan({ projects: projects.data?.projects, projectId: draft.projectId, available: Boolean(kind) && !kind?.refusal, busy }) && inputsReady(kind, draft.inputs);
  return <Section title={t("work.title")} testId="work-compose">
    {notice && <Blocked message={t(notice)} />}
    {draftId && <Blocked message={t("draft.completing")} next={t("draft.completing.next")} />}
    {tooLong > 0 && <Blocked message={t("draft.tooLong", { count: tooLong, max: MAX_TEXT })} />}
    {projects.loading && <Loading />}
    {Boolean(projects.error) && <Failed error={projects.error} onRetry={projects.reload} />}
    {Boolean(kinds.error) && <Failed error={kinds.error} onRetry={kinds.reload} />}
    {projects.data && list.length === 0 && <Disabled reason={t("work.noProjects")} />}
    <form className="control-form" aria-label={t("work.title")} onSubmit={(event) => void submit(event)}>
      <label>{t("work.project")}<select className="control-input" name="project" required disabled={Boolean(draftId)} value={draft.projectId} onChange={(e) => onDraft({ ...draft, projectId: e.target.value, inputs: emptyInputs(kind) })}>
        <option value="">{t("work.chooseProject")}</option>{list.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
      <KindSelect kinds={kinds.data?.kinds ?? []} value={draft.kind} onChange={choose} name="work-kind" label={t("work.capability")} manual={draftId && !draft.kind ? t("draft.chooseKind") : undefined} />
      <KindFields auth={auth} projectId={draft.projectId} kind={kind} values={draft.inputs} onValues={(inputs) => onDraft({ ...draft, inputs })} />
      <label>{t("work.requestTitle")}<input className="control-input" name="title" required maxLength={300} value={draft.title} onChange={(e) => onDraft({ ...draft, title: e.target.value })} /></label>
      <label>{t(summary ? "work.summaryText" : draft.kind === CHECK_KIND ? "work.requestText" : "kind.note")}<textarea className="control-input" name="text" required={words || draft.kind === CHECK_KIND} rows={4} maxLength={MAX_TEXT} value={draft.text} onChange={(e) => onDraft({ ...draft, text: e.target.value })} /></label>
      <button className="control-button product-primary" type="submit" disabled={!ready}>{busy ? t("state.loading") : t("work.makePlan")}</button>
    </form>
    {Boolean(error) && <WorkFailed error={error} />}
  </Section>;
}
