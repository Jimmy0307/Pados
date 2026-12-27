// SPDX-License-Identifier: AGPL-3.0-only
// The question form of AI Chat: which authorized model, which project documents, the question. A model that may not be
// used in this project is listed with its reason and cannot be chosen; the server checks again.
import { useEffect, useMemo, useState, type FormEvent, type KeyboardEvent, type ReactElement } from "react";
import type { ChatModel, ContextMode, ModelChoice } from "./chat-api";
import { reasonKey } from "./chat-view";
import type { Task } from "./ai-options-api";
import { PictureTray, type PictureDesk } from "./chat-pictures";
import type { ControlAuth } from "./control-auth";
import { HttpError } from "./http";
import { useT } from "./i18n";
import { listDocuments as listKnowledge, type KnowledgeDocument } from "./knowledge-api";
import { ModelAdvice } from "./model-advice";
import { listDocuments } from "./product-api";
import { useLoad } from "./product-load";
import { statusText } from "./status-label";
import { Blocked, Empty, Failed, Loading } from "./product-ui";

export type Ask = { question: string; pictures: string[]; choice: ModelChoice };
export type CloudAsk = { question: string; pictures: string[]; mode: ContextMode; documents: string[]; knowledge_documents: string[]; task: Task };
const MODES: ContextMode[] = ["SEARCH", "SELECTED", "OFF"];
const MAX_DOCUMENTS = 20;
const QUESTION_MAX = 16_000;
const keyOf = (model: ChatModel) => `${model.provider_id}|${model.model_ref}`;

export type ChatFormProps = {
  auth: ControlAuth; projectId: string; classification: string; models: ChatModel[]; busy: boolean; blocked: boolean;
  onSend: (ask: Ask) => Promise<boolean>; onChoice: (choice: ModelChoice | null, changed: boolean) => void; onOpenModels: () => void;
  onCloud: (ask: CloudAsk, onSent: () => void) => void; pictures: PictureDesk; usedPictures: string[]; onChecked: () => void;
};

export function ChatForm({ auth, projectId, classification, models, busy, blocked, onSend, onChoice, onOpenModels, onCloud, pictures, usedPictures, onChecked }: ChatFormProps): ReactElement {
  const t = useT();
  const usable = models.filter((item) => item.usable);
  const [picked, setPicked] = useState("");
  const [task, setTask] = useState<Task>("QUESTION");
  const [mode, setMode] = useState<ContextMode>("SEARCH");
  const [documents, setDocuments] = useState<string[]>([]);
  const [knowledge, setKnowledge] = useState<string[]>([]);
  const [fallback, setFallback] = useState(false);
  const [question, setQuestion] = useState("");
  const [changed, setChanged] = useState(false); // whether the person chose these settings or they are the defaults
  const model = usable.find((item) => keyOf(item) === picked) ?? usable.find((item) => item.measured); // a gateway is never the default: its data leaves this computer
  const choice = useMemo<ModelChoice | null>(() => model ? { provider_id: model.provider_id, model_ref: model.model_ref, mode,
    documents: mode === "SELECTED" ? documents : [], knowledge_documents: mode === "SELECTED" ? knowledge : [], fallback } : null, [model?.provider_id, model?.model_ref, mode, documents, knowledge, fallback]);
  useEffect(() => { onChoice(choice, changed); }, [choice, changed]);
  if (!usable.length) {
    return <><Blocked message={t("chat.model.none")} next={t("chat.model.none.next")}><button className="control-button" type="button" onClick={onOpenModels}>{t("chat.model.open")}</button></Blocked><Unusable models={models} /></>;
  }
  const typed = !busy && !blocked && !pictures.busy && question.trim().length > 0 && (mode !== "SELECTED" || documents.length + knowledge.length > 0);
  const ready = typed && choice !== null && (!pictures.chosen.length || model?.pictures?.supported === true);
  async function submit(event?: FormEvent): Promise<void> {
    event?.preventDefault();
    if (!ready || !choice || !await onSend({ question: question.trim(), pictures: pictures.chosen, choice })) return;
    sent();
  }
  function sent(): void {
    setQuestion((now) => now === question ? "" : now); // what was typed meanwhile stays
    pictures.sent(pictures.chosen); // those of this question: the offer keeps the function of its own moment
  }
  function onKey(event: KeyboardEvent): void {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey) && !event.nativeEvent.isComposing) void submit();
  }
  return <form className="chat-form" onSubmit={(event) => void submit(event)} aria-label={t("chat.question")}>
    <label className="chat-field">{t("chat.question")}<textarea className="control-input" name="question" rows={3} maxLength={QUESTION_MAX} placeholder={t("chat.question.placeholder")}
      value={question} onKeyDown={onKey} onChange={(event) => setQuestion(event.target.value)} /></label>
    <div className="product-actions"><button className="control-button product-primary" type="submit" disabled={!ready}>{t(busy ? "chat.sending" : "chat.send")}</button>
      <button className="control-button" type="button" disabled={!typed} onClick={() => onCloud({ question: question.trim(), pictures: pictures.chosen, mode, documents: mode === "SELECTED" ? documents : [],
        knowledge_documents: mode === "SELECTED" ? knowledge : [], task }, sent)}>{t("cloud.open")}</button></div>
    <PictureTray auth={auth} projectId={projectId} desk={pictures} used={usedPictures} model={model} blocked={busy || blocked} onChecked={onChecked} />
    <div className="provider-form" onChange={() => setChanged(true)}>
      <label>{t("chat.model")}<select className="control-input" name="chat-model" value={model ? keyOf(model) : ""} onChange={(event) => setPicked(event.target.value)}>
        {!model && <option value="">{t("chat.model.choose")}</option>}
        {usable.map((item) => <option key={keyOf(item)} value={keyOf(item)}>{item.model} · {item.provider_name}</option>)}</select>
        {model && <small>{t(model.measured ? "chat.model.measured" : "chat.model.gateway")}</small>}
        {model && <small>{t(model.pictures?.supported ? "picture.sight.yes" : model.pictures?.supported === false ? "picture.sight.no" : "picture.sight.unknown")}</small>}
        {model?.streaming === false && <small>{t("chat.model.wholeAnswer")}</small>}</label>
      <label>{t("chat.context")}<select className="control-input" name="chat-context" value={mode} onChange={(event) => setMode(event.target.value as ContextMode)}>
        {MODES.map((item) => <option key={item} value={item}>{t(`chat.context.${item}`)}</option>)}</select>
        <small>{t("chat.classification", { level: classification })}</small></label>
    </div>
    {mode === "SELECTED" && <DocumentPicker auth={auth} projectId={projectId} chosen={documents} onChange={(chosen) => { setDocuments(chosen); setChanged(true); }} />}
    {mode === "SELECTED" && <KnowledgePicker auth={auth} projectId={projectId} chosen={knowledge} onChange={(chosen) => { setKnowledge(chosen); setChanged(true); }} />}
    {usable.length > 1 && <label className="chat-check"><input type="checkbox" checked={fallback} onChange={(event) => { setFallback(event.target.checked); setChanged(true); }} /> {t("chat.fallback")}</label>}
    <ModelAdvice auth={auth} projectId={projectId} question={question} task={task} onTask={setTask} onUse={(providerId, modelRef) => { setPicked(`${providerId}|${modelRef}`); setChanged(true); }} />
    <Unusable models={models} />
  </form>;
}

function DocumentPicker({ auth, projectId, chosen, onChange }: { auth: ControlAuth; projectId: string; chosen: string[]; onChange: (documents: string[]) => void }): ReactElement {
  const t = useT();
  const found = useLoad(() => listDocuments(auth, projectId), [auth, projectId]);
  if (found.error) return <Failed error={found.error} onRetry={found.reload} />;
  if (!found.data) return <Loading />;
  if (!found.data.documents.length) return <Empty messageKey="chat.context.noDocuments" />;
  return <fieldset className="chat-documents"><legend>{t("chat.context.choose")}</legend>
    {found.data.documents.map((item) => { const on = chosen.includes(item.path);
      return <label className="chat-check" key={item.path}><input type="checkbox" checked={on} disabled={!on && chosen.length >= MAX_DOCUMENTS}
        onChange={() => onChange(on ? chosen.filter((path) => path !== item.path) : [...chosen, item.path])} /> {item.path}</label>; })}</fieldset>;
}

const PAGE = 100;

/** Documents of the knowledge base. Without one, the project's files can still be chosen. */
function KnowledgePicker({ auth, projectId, chosen, onChange }: { auth: ControlAuth; projectId: string; chosen: string[]; onChange: (documents: string[]) => void }): ReactElement {
  const t = useT();
  const [pages, setPages] = useState(1);
  const found = useLoad(async () => {
    const read = await Promise.all(Array.from({ length: pages }, (_, page) => listKnowledge(auth, projectId, false, page * PAGE, PAGE)));
    return { documents: read.flatMap((item) => item.documents), total: read[0].total };
  }, [auth, projectId, pages]);
  if (found.error instanceof HttpError && found.error.code === "KNOWLEDGE_NOT_CONFIGURED") return <p className="control-muted" data-testid="chat-no-knowledge">{t("chat.context.noKnowledge")}</p>;
  if (found.error) return <Failed error={found.error} onRetry={found.reload} />;
  if (!found.data) return <Loading />;
  const { documents, total } = found.data;
  if (!documents.length) return <Empty messageKey="chat.context.knowledgeEmpty" />;
  const file = (item: KnowledgeDocument) => item.latest_version && item.latest_version.file_name !== item.title ? ` (${item.latest_version.file_name})` : "";
  return <fieldset className="chat-documents" data-testid="chat-knowledge-documents"><legend>{t("chat.context.chooseKnowledge")}</legend>
    {documents.map((item) => { const on = chosen.includes(item.id);
      return <label className="chat-check" key={item.id}><input type="checkbox" checked={on} disabled={!on && chosen.length >= MAX_DOCUMENTS}
        onChange={() => onChange(on ? chosen.filter((id) => id !== item.id) : [...chosen, item.id])} /> {item.title}{file(item)} · {statusText(t, item.classification)}</label>; })}
    {documents.length < total && <button className="control-button" type="button" onClick={() => setPages((now) => now + 1)}>{t("chat.context.more", { shown: documents.length, total })}</button>}</fieldset>;
}

function Unusable({ models }: { models: ChatModel[] }): ReactElement | null {
  const t = useT();
  const refused = models.filter((item) => !item.usable);
  if (!refused.length) return null;
  return <details data-testid="chat-unusable"><summary>{t("chat.model.unusable", { count: refused.length })}</summary>
    <ul className="chat-list">{refused.map((item) => <li key={keyOf(item)}><strong>{item.model}</strong> · {item.provider_name}: {item.code ? t(reasonKey(item.code)) : ""} <code>{item.code}</code></li>)}</ul></details>;
}
