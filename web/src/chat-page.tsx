// SPDX-License-Identifier: AGPL-3.0-only
// AI 對話 (AI Chat): questions to a model that is authorized for the project, with the project's own documents as
// context. The page reads and asks; it has no control that changes a project. "Create a work request" only opens the
// existing work page with a draft.
import { useEffect, useRef, useState, type ReactElement } from "react";
import { AskFirst } from "./ask-first";
import { applySummary, askAgain, askQuestion, cancelAnswer, chatModels, continueConversation, createConversation, deleteConversation, listConversations, readConversation, type ChatMessage, type ChatModel, type ModelChoice, type StreamEvent, type SummaryMethod } from "./chat-api";
import { approveCloud, cloudOffers, type CloudOffer, type CloudOffers, type CloudRequest } from "./ai-options-api";
import { Answer } from "./chat-answer";
import { ContinueOffer, SummaryDraft, UsedSummary } from "./chat-continue";
import { ChatForm, type Ask } from "./chat-form";
import { usePictures } from "./chat-pictures";
import { useAnswerStream } from "./chat-stream";
import { applyEvent, continuedTitle, dropsHistory, isActive, isCarrier, isSummaryDraft, mergeSaved, titleFrom, workDraft } from "./chat-view";
import { CloudPanel } from "./cloud-offer";
import { hasControlAuth, isOperatorAuth, type ControlAuth } from "./control-auth";
import { HttpError } from "./http";
import { useT } from "./i18n";
import { isSessionLost } from "./identity";
import { PictureThumb } from "./picture-thumb";
import { listProjects } from "./product-api";
import { newKey } from "./product-flow";
import { useLoad } from "./product-load";
import { Disabled, Empty, Failed, Loading, Section } from "./product-ui";

type Access = { auth: ControlAuth; onSessionLost?: (error: unknown) => void };
type Draft = { title: string; text: string };
/** The open project and conversation are in the page address. */
export type ChatTarget = { projectId: string | null; conversationId: string | null };
/** ``STARTED``: a first question made it, so its thread stays. ``CONTINUED``: made from the open one, which is already saved. */
export type ChatOpening = "CHOSEN" | "STARTED" | "CONTINUED";
export type ChatPageProps = Access & { target: ChatTarget; visit: number; onTarget: (target: ChatTarget, how: ChatOpening) => void;
  onOpenWork: (projectId: string, loopId: undefined, draft: Draft) => void; onOpenModels: () => void };

export function ChatPage({ auth, onSessionLost, target, visit, onTarget, onOpenWork, onOpenModels }: ChatPageProps): ReactElement {
  const t = useT();
  const projects = useLoad(hasControlAuth(auth) ? () => listProjects(auth) : null, [auth], onSessionLost);
  if (!hasControlAuth(auth)) return <Disabled reason={t("auth.required")} />;
  const list = projects.data?.projects ?? [];
  const projectId = list.find((item) => item.id === target.projectId)?.id ?? (!target.projectId && list.length === 1 ? list[0].id : "");
  const conversationId = target.projectId === projectId ? target.conversationId : null;
  return <>
    <div className="control-heading"><div><span className="control-eyebrow">PADOS</span><h1>{t("chat.title")}</h1><p>{t("chat.detail")}</p></div></div>
    {projects.loading && !projects.data && <Loading />}
    {Boolean(projects.error) && <Failed error={projects.error} onRetry={projects.reload} />}
    {projects.data && <label className="chat-field">{t("chat.project")}<select className="control-input" name="chat-project" value={projectId} onChange={(event) => onTarget({ projectId: event.target.value || null, conversationId: null }, "CHOSEN")}>
      <option value="">{t("chat.project.choose")}</option>{list.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>}
    {projects.data && target.projectId && !projectId && <Disabled reason={t("chat.project.missing")} />}
    {projectId && <ProjectChat key={projectId} auth={auth} onSessionLost={onSessionLost} projectId={projectId} conversationId={conversationId} visit={visit} onOpenModels={onOpenModels}
      onConversation={(id, how) => onTarget({ projectId, conversationId: id }, how)}
      onWork={(draft) => onOpenWork(projectId, undefined, draft)} />}
  </>;
}

type ProjectChatProps = Access & { projectId: string; conversationId: string | null; visit: number; onConversation: (id: string | null, how: ChatOpening) => void; onWork: (draft: Draft) => void; onOpenModels: () => void };

function ProjectChat({ auth, onSessionLost, projectId, conversationId, visit, onConversation, onWork, onOpenModels }: ProjectChatProps): ReactElement {
  const t = useT();
  // The conversation of a first question that was refused. It is empty, so the next first question uses it.
  const [unused, setUnused] = useState<string | null>(null);
  // A new thread per opened entry; a first question keeps its thread. An answer that comes after the person left changes no address.
  const shown = useRef<number | null>(visit);
  useEffect(() => { shown.current = visit; return () => { shown.current = null; }; }, [visit]);
  const [error, setError] = useState<unknown>(null);
  const models = useLoad(() => chatModels(auth, projectId), [auth, projectId], onSessionLost);
  const conversations = useLoad(() => listConversations(auth, projectId), [auth, projectId], onSessionLost);
  const rows = conversations.data?.conversations ?? [];
  function open(id: string | null): void { onConversation(id, "CHOSEN"); setError(null); }
  async function removeConversation(id: string): Promise<void> {
    try { await deleteConversation(auth, id); setUnused((now) => now === id ? null : now); open(null); conversations.reload(); } catch (failure) { setError(failure); }
  }
  return <div className="chat-layout">
    <Section title={t("chat.conversations")} testId="chat-conversations">
      <button className="control-button" type="button" onClick={() => open(null)}>{t("chat.new")}</button>
      {Boolean(conversations.error) && <Failed error={conversations.error} onRetry={conversations.reload} />}
      {conversations.data && !rows.length && <Empty messageKey="chat.conversations.empty" />}
      <ul className="chat-conversations">{rows.map((item) => <li key={item.id}>
        <button type="button" className="control-table-button" aria-current={item.id === conversationId} onClick={() => open(item.id)}>{item.title}</button></li>)}</ul>
      {conversationId && isOperatorAuth(auth) && <AskFirst key={conversationId} label={t("chat.delete")} question={t("chat.delete.confirm")} yes={t("chat.delete.yes")} no={t("chat.delete.no")} onConfirm={() => void removeConversation(conversationId)} />}
      {Boolean(error) && <Failed error={error} />}
    </Section>
    <div>
      {models.loading && !models.data && <Loading />}
      {Boolean(models.error) && <><Failed error={models.error} onRetry={models.reload} /><p className="control-muted" data-testid="chat-asking-off">{t("chat.askingOff")}</p></>}
      <Thread key={visit} auth={auth} onSessionLost={onSessionLost} projectId={projectId} conversationId={conversationId}
        classification={models.data?.classification ?? ""} models={models.data?.models ?? null} onWork={onWork} onOpenModels={onOpenModels} unused={unused} onUnused={setUnused} onChecked={models.reload} onOpen={(id) => { onConversation(id, "CONTINUED"); conversations.reload(); }}
        onStarted={(id) => { if (shown.current === visit) onConversation(id, "STARTED"); conversations.reload(); }} />
    </div>
  </div>;
}

/** An address can join a project with a conversation of another one; that is no conversation of this project. */
async function conversationOf(auth: ControlAuth, projectId: string, conversationId: string): ReturnType<typeof readConversation> {
  const found = await readConversation(auth, conversationId);
  if (found.conversation.project_id !== projectId) throw new HttpError("SERVER_ERROR", 404, "CONVERSATION_NOT_FOUND", "", false, "NO");
  return found;
}

type ThreadProps = Access & { projectId: string; conversationId: string | null; classification: string; models: ChatModel[] | null;  // null: not known, so nobody can ask
  unused: string | null; onUnused: (conversationId: string | null) => void;
  onWork: (draft: Draft) => void; onOpenModels: () => void; onStarted: (conversationId: string) => void; onOpen: (conversationId: string) => void; onChecked: () => void };

function Thread({ auth, onSessionLost, projectId, conversationId, classification, models, unused, onUnused, onWork, onOpenModels, onStarted, onOpen, onChecked }: ThreadProps): ReactElement {
  const t = useT();
  const usable = models?.filter((item) => item.usable) ?? [];
  const saved = useLoad(conversationId ? () => conversationOf(auth, projectId, conversationId) : null, [auth, projectId, conversationId], onSessionLost);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [form, setForm] = useState<{ choice: ModelChoice | null; changed: boolean }>({ choice: null, changed: false });
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [stopping, setStopping] = useState("");
  const [cloud, setCloud] = useState<{ conversationId: string; request: CloudRequest; found: CloudOffers; onSent?: () => void } | null>(null);
  const [attempt, setAttempt] = useState<{ signature: string; key: string } | null>(null);
  // A failed read has no data: what is on the page stays, and so does a running answer.
  useEffect(() => { if (saved.data) setMessages((now) => mergeSaved(now, saved.data?.messages ?? [])); }, [saved.data]);
  const active = messages.find((item) => item.role === "assistant" && isActive(item.state)) ?? null;
  const update = (event: StreamEvent) => setMessages((now) => now.map((item) => item.id === active?.id ? applyEvent(item, event) : item));
  const stream = useAnswerStream(auth, active, update);
  const usedPictures = messages.flatMap((item) => item.role === "user" ? (item.context.pictures ?? []).map((one) => one.id) : []);
  // A picture needs its conversation before the question exists; it stays empty until the question is asked.
  const pictures = usePictures(auth, conversationId ?? unused, usedPictures, async () => {
    const known = conversationId ?? unused;
    if (known) return known;
    const made = (await createConversation(auth, projectId, t("picture.conversation"))).conversation.id;
    onUnused(made);
    return made;
  });

  function failed(failure: unknown): void {
    setError(failure);
    if (isSessionLost(failure)) onSessionLost?.(failure);
  }
  // The same question keeps its key until it was accepted, so pressing Send again after a lost reply asks once.
  function keyFor(signature: string): string {
    if (attempt?.signature === signature) return attempt.key;
    const key = newKey("chat");
    setAttempt({ signature, key });
    return key;
  }
  async function send(ask: Ask): Promise<boolean> {
    setBusy(true);
    setError(null);
    let target = conversationId ?? unused;
    try {
      target ??= (await createConversation(auth, projectId, titleFrom(ask.question))).conversation.id;
      await askQuestion(auth, target, ask.question, ask.pictures, ask.choice, keyFor(JSON.stringify(ask)));
      setAttempt(null);
      if (target === unused) onUnused(null);
      return true;
    } catch (failure) {
      // Only a refusal proves that a new conversation stayed empty; after a lost reply the question may be in it.
      if (target && !conversationId && failure instanceof HttpError && failure.status >= 400 && failure.status < 500) onUnused(failure.status === 404 ? null : target);
      failed(failure);
      return false;
    } finally {
      if (target && target !== conversationId) onStarted(target);
      else saved.reload();
      setBusy(false);
    }
  }
  async function again(message: ChatMessage): Promise<void> {
    setBusy(true);
    setError(null);
    // The settings of the first attempt, unless the person changed the form or that model may not be used any more.
    const same = usable.some((item) => item.provider_id === message.model.provider_id && item.model_ref === message.model.model_ref);
    const other = form.changed || !same ? form.choice : null;
    try {
      await askAgain(auth, message.id, other, keyFor(JSON.stringify([message.id, other])));
      setAttempt(null);
      saved.reload();
    } catch (failure) { failed(failure); } finally { setBusy(false); }
  }
  // Looking sends nothing to anybody; only the button inside the offer does.
  async function lookAtCloud(request: CloudRequest, onSent?: () => void): Promise<void> {
    setBusy(true);
    setError(null);
    setCloud(null);
    let target = conversationId ?? unused;
    try {
      target ??= (await createConversation(auth, projectId, titleFrom(request.question))).conversation.id;
      if (!conversationId) onUnused(target);
      setCloud({ conversationId: target, request, found: await cloudOffers(auth, target, request), onSent });
    } catch (failure) { failed(failure); } finally { setBusy(false); }
  }
  async function approve(offer: CloudOffer): Promise<void> {
    if (!cloud) return;
    setBusy(true);
    setError(null);
    try {
      await approveCloud(auth, cloud.conversationId, cloud.request, offer.offer_id, keyFor(JSON.stringify([offer.offer_id, cloud.request])));
      setAttempt(null);
      setCloud(null);
      cloud.onSent?.();
      if (cloud.conversationId === unused) onUnused(null);
      if (cloud.conversationId !== conversationId) onStarted(cloud.conversationId);
      else saved.reload();
    } catch (failure) {
      failed(failure);
      if (failure instanceof HttpError && failure.status === 409) setCloud(null);  // the offer is not valid any more
    } finally { setBusy(false); }
  }
  const cloudFor = (message: ChatMessage) => message.model.measured || message.model.escalation
    ? () => void lookAtCloud({ question: "", message_id: message.id, mode: message.context.mode ?? "OFF", documents: [], knowledge_documents: [], pictures: [], task: null }) : undefined;
  async function stop(message: ChatMessage): Promise<void> {
    setStopping(message.id);
    try { await cancelAnswer(auth, message.id); } catch (failure) { failed(failure); setStopping(""); }
  }
  async function goOn(withModel: boolean): Promise<void> {
    if (!conversationId || !saved.data) return;
    setBusy(true);
    setError(null);
    const model = withModel && form.choice ? { provider_id: form.choice.provider_id, model_ref: form.choice.model_ref } : null;
    try {
      const key = keyFor(JSON.stringify(["continue", conversationId, model]));
      const made = await continueConversation(auth, conversationId, continuedTitle(saved.data.conversation.title, t), model, key);
      onOpen(made.conversation.id);
    } catch (failure) { failed(failure); setBusy(false); }
  }
  async function takeSummary(text: string, method: SummaryMethod): Promise<void> {
    if (!conversationId) return;
    setBusy(true);
    setError(null);
    try {
      const found = await applySummary(auth, conversationId, text, method);
      setMessages((now) => mergeSaved(now, found.messages));
    } catch (failure) { failed(failure); } finally { setBusy(false); }
  }
  const carrier = messages.find(isCarrier);
  const drafting = carrier !== undefined && carrier.context.status !== "USED";
  const full = saved.data?.full === true || (error instanceof HttpError && error.code === "CHAT_CONVERSATION_FULL");
  const local = usable.find((item) => item.measured && item.provider_id === form.choice?.provider_id && item.model_ref === form.choice?.model_ref);
  const access = { auth, project: projectId, onSessionLost };
  const shown = messages.filter((item) => !isCarrier(item) && (drafting || !isSummaryDraft(item)));
  const questionOf = (message: ChatMessage) => messages.find((item) => item.id === message.reply_to)?.content ?? "";
  return <Section title={t("chat.title")} testId="chat-thread">
    {saved.loading && !saved.data && <Loading />}
    {Boolean(saved.error) && <Failed error={saved.error} onRetry={saved.reload} />}
    {carrier && !drafting && <UsedSummary carrier={carrier} onOpen={onOpen} />}
    <div className="chat-messages">{shown.map((message) => message.role === "user"
      ? <div className="chat-question" key={message.id}><strong>{t("chat.you")}</strong><p>{message.content}</p>
        {Boolean(message.context.pictures?.length) && <div className="chat-picture-list">{message.context.pictures?.map((item) => <PictureThumb key={item.id} auth={auth} picture={item}>
          {!pictures.chosen.includes(item.id) && <button className="control-button" type="button" disabled={busy} onClick={() => pictures.toggle(item.id)}>{t("picture.again")}</button>}</PictureThumb>)}</div>}</div>
      : <Answer key={message.id} message={message} access={access} link={stream.link} busy={busy || Boolean(active)} stopping={stopping === message.id} canAskAgain={usable.length > 0}
        onStop={() => void stop(message)} onAgain={() => void again(message)} onReload={() => { saved.reload(); stream.again(); }}
        onCloud={isSummaryDraft(message) ? undefined : cloudFor(message)}
        onWorkRequest={isSummaryDraft(message) ? undefined : () => onWork(workDraft(questionOf(message), message.content, t))} />)}</div>
    {carrier && drafting && <SummaryDraft carrier={carrier} drafts={shown.filter(isSummaryDraft)} writing={Boolean(active)} busy={busy} onUse={(text, method) => void takeSummary(text, method)} />}
    {conversationId && !drafting && !active && (full || dropsHistory(messages)) && <ContinueOffer full={full} model={local?.model ?? null} busy={busy} onContinue={(withModel) => void goOn(withModel)} />}
    {Boolean(error) && <Failed error={error} />}
    {cloud && <CloudPanel found={cloud.found} busy={busy} onApprove={(offer) => void approve(offer)} onClose={() => setCloud(null)} />}
    {models && <ChatForm auth={auth} projectId={projectId} classification={classification} models={models} busy={busy} blocked={Boolean(active) || drafting || full} onSend={send} pictures={pictures} usedPictures={usedPictures} onChecked={onChecked}
      onChoice={(choice, changed) => setForm({ choice, changed })} onOpenModels={onOpenModels}
      onCloud={(ask, onSent) => void lookAtCloud({ ...ask, message_id: null }, onSent)} />}
  </Section>;
}
