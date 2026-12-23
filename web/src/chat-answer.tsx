// SPDX-License-Identifier: AGPL-3.0-only
// One answer of AI Chat: its state, the text as it is, what was given to the model, what it refers to and what it used.
// Every answer carries the unverified label. The only way from here to an action is a draft that a person reviews.
import { useState, type ReactElement } from "react";
import type { ChatContext, ChatMessage, ChatSource, Citation } from "./chat-api";
import type { Link } from "./chat-stream";
import { amount, isActive, isPartial, isSummaryDraft, reasonKey, stateTone, usageText } from "./chat-view";
import { hasMessage, useT } from "./i18n";
import type { KnowledgeAccess } from "./knowledge-api";
import { EvidenceView } from "./knowledge-search";
import { MarkdownPreview } from "./product-ui";

const placeOf = (source: ChatSource, t: ReturnType<typeof useT>): string => source.place
  ? t("chat.source.place", { document: source.document, place: source.place })
  : t("chat.source.lines", { document: source.document, first: source.first_line, last: source.last_line });

/** Opens the passage in the knowledge base: the quotation inside the text around it. Project files have none. */
function Passage({ access, source }: { access?: KnowledgeAccess; source: ChatSource | undefined }): ReactElement | null {
  const t = useT();
  const [open, setOpen] = useState(false);
  if (!access || !source?.evidence_id) return null;
  return <><button className="control-button chat-passage" type="button" aria-expanded={open} aria-label={`${t(open ? "knowledge.evidence.close" : "knowledge.evidence.open")} [${source.id}]`}
    onClick={() => setOpen(!open)}>{t(open ? "knowledge.evidence.close" : "knowledge.evidence.open")}</button>
    {open && <EvidenceView access={access} id={source.evidence_id} />}</>;
}

function Sources({ context, access }: { context: ChatContext; access?: KnowledgeAccess }): ReactElement {
  const t = useT();
  const sources = context.sources ?? [];
  if (!sources.length) return <p className="control-muted">{t("chat.sources.none")}</p>;
  return <details data-testid="chat-sources"><summary>{t("chat.sources", { count: sources.length })}</summary>
    <ul className="chat-list">{sources.map((source) => <li key={source.id}><code>[{source.id}]</code>{" "}
      {placeOf(source, t)}
      <blockquote>{source.snippet}</blockquote><Passage access={access} source={source} /></li>)}</ul></details>;
}

function Omitted({ context }: { context: ChatContext }): ReactElement | null {
  const t = useT();
  const omitted = context.omitted ?? [];
  const dropped = context.history_dropped ?? 0;
  if (!omitted.length && !dropped && !context.truncated) return null;
  const why = (reason: string) => { const key = `chat.omitted.${reason}`; return hasMessage(key) ? t(key) : reason; };
  return <div className="product-state product-state-blocked" data-testid="chat-truncated">
    {context.truncated && <strong>{t("chat.truncated")}</strong>}
    {dropped > 0 && <span>{t("chat.truncated.history", { count: dropped })}</span>}
    {omitted.length > 0 && <ul className="chat-list">{omitted.map((item) => <li key={`${item.document}${item.reason}`}><code>{item.document}</code> {why(item.reason)}</li>)}</ul>}
  </div>;
}

function Citations({ message, access }: { message: ChatMessage; access?: KnowledgeAccess }): ReactElement | null {
  const t = useT();
  if (!message.citations.length) return null;
  const sourceOf = (citation: Citation) => message.context.sources?.find((item) => item.id === citation.source);
  const place = (citation: Citation) => { const source = sourceOf(citation); return source ? placeOf(source, t) : ""; };
  return <div data-testid="chat-citations"><h4>{t("chat.citations")}</h4>
    <ul className="chat-list">{message.citations.map((citation) => <li key={citation.reference} data-status={citation.status}>
      <code>{citation.reference}</code> {place(citation)} <span className={`control-status control-status-${citation.status === "GIVEN" ? "unknown" : "warning"}`}>{t(`chat.citation.${citation.status}`)}</span> <Passage access={access} source={sourceOf(citation)} /></li>)}</ul></div>;
}

export type AnswerProps = {
  message: ChatMessage; access?: KnowledgeAccess; link: Link; busy: boolean; stopping: boolean; canAskAgain: boolean;
  onStop: () => void; onAgain: () => void; onReload: () => void; onWorkRequest?: () => void; onCloud?: () => void;
};

function Actions({ message, busy, stopping, canAskAgain, onStop, onAgain, onWorkRequest, onCloud }: AnswerProps): ReactElement {
  const t = useT();
  if (isActive(message.state)) {
    return <div className="product-actions"><button className="control-button" type="button" disabled={stopping} onClick={onStop}>{t(stopping ? "chat.stopping" : "chat.stop")}</button></div>;
  }
  return <div className="product-actions">
    <button className="control-button" type="button" disabled={busy || !canAskAgain} onClick={onAgain}>{t("chat.again")}</button>
    {onCloud && message.state !== "COMPLETE" && <button className="control-button" type="button" disabled={busy} onClick={onCloud}>{t("cloud.open")}</button>}
    {onWorkRequest && <button className="control-button" type="button" title={t("chat.workRequest.help")} onClick={onWorkRequest}>{t("chat.workRequest")}</button>}
  </div>;
}

export function Answer(props: AnswerProps): ReactElement {
  const t = useT();
  const { message, link } = props;
  const active = isActive(message.state);
  const { window, reserved_for_answer: reserved, estimated_input_tokens: input } = message.context;
  return <article className="chat-answer" data-testid={`answer-${message.id}`} data-state={message.state} aria-busy={active}>
    <header><strong>{message.model.model ?? "—"}</strong>
      <span className={`control-status control-status-${stateTone(message.state)}`} role="status" data-testid="answer-state">{t(`chat.state.${message.state}`)}</span>
      <span className="product-badge" title={t("chat.unverified.help")} data-testid="unverified-label">{t("chat.unverified")}</span></header>
    {message.model.fallback_from && <p className="product-waiting" data-testid="chat-fallback">{t("chat.fallback.used", { model: message.model.fallback_from.model })}</p>}
    {message.model.escalation && <p className="product-waiting" data-testid="chat-escalated">{t("cloud.sent")}</p>}
    {active && message.model.streaming === false && <p className="control-muted">{t("chat.model.wholeAnswer")}</p>}
    {message.content && <MarkdownPreview source={message.content} />}
    {active && link === "RECONNECTING" && <p className="control-muted" role="status">{t("chat.reconnecting")}</p>}
    {active && link === "LOST" && <div className="product-state product-state-failed" role="alert"><span>{t("chat.disconnected")}</span>
      <button className="control-button" type="button" onClick={props.onReload}>{t("chat.reload")}</button></div>}
    {isPartial(message) && <p className="control-muted" data-testid="chat-partial">{t("chat.partial")}</p>}
    {message.error_code && <p className="chat-reason" data-testid="chat-reason">{t(reasonKey(message.error_code))} <code>{message.error_code}</code></p>}
    <Omitted context={message.context} />
    {Boolean(message.context.history_shortened) && <small className="control-muted">{t("chat.summary.shortened", { count: message.context.history_shortened ?? 0 })}</small>}
    {!isSummaryDraft(message) && <><Citations message={message} access={props.access} />
      <Sources context={message.context} access={props.access} />
      {message.context.earlier_question_used && <small className="control-muted" data-testid="chat-earlier">{t("chat.sources.earlier")}</small>}</>}
    {window !== undefined && <small className="control-muted">{t("chat.budget", { window, reserved: reserved ?? 0, input: input ?? 0 })}</small>}
    {!active && <small className="control-muted" data-testid="answer-usage">{usageText(message.usage, t)}
      {message.usage?.cost && <> · {message.usage.currency} {amount(message.usage.cost)} ({t(`basis.${message.usage.cost_basis}`)})</>}</small>}
    <Actions {...props} />
  </article>;
}
