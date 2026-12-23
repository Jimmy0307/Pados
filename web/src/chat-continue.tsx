// SPDX-License-Identifier: AGPL-3.0-only
// Going on in a new conversation. A summary is made only when a person asks for it, stays a draft that can be edited
// until it is used, and says all the time that it is unverified. Without a model, the last questions and answers are
// carried over as they are.
import { useState, type ReactElement } from "react";
import type { ChatMessage } from "./chat-api";
import { summaryChoices } from "./chat-view";
import { useT } from "./i18n";
import { MarkdownPreview } from "./product-ui";

const SUMMARY_MAX = 8000;

export type ContinueOfferProps = { full: boolean; model: string | null; busy: boolean; onContinue: (withModel: boolean) => void };

/** Offered when earlier questions no longer fit, or when the conversation takes no more. ``model`` is a local one. */
export function ContinueOffer({ full, model, busy, onContinue }: ContinueOfferProps): ReactElement {
  const t = useT();
  return <div className="product-state product-state-blocked" data-testid="chat-continue">
    <strong>{t(full ? "chat.continue.full" : "chat.continue.dropped")}</strong>
    <span>{t("chat.continue.detail")}</span>
    {!model && <span>{t("chat.continue.noModel")}</span>}
    <div className="product-actions">
      <button className="control-button product-primary" type="button" disabled={busy || !model} onClick={() => onContinue(true)}>{model ? t("chat.continue.model", { model }) : t("chat.continue.modelOff")}</button>
      <button className="control-button" type="button" disabled={busy} onClick={() => onContinue(false)}>{t("chat.continue.lastTurns")}</button></div>
  </div>;
}

export type SummaryDraftProps = {
  carrier: ChatMessage; drafts: ChatMessage[]; writing: boolean; busy: boolean;
  onUse: (text: string, method: "MODEL" | "LAST_TURNS") => void;
};

/** The text a person reads and may change. What they typed is never replaced by text that arrives later. */
export function SummaryDraft({ carrier, drafts, writing, busy, onUse }: SummaryDraftProps): ReactElement {
  const t = useT();
  const { model, lastTurns, start } = summaryChoices(carrier, drafts);
  const [typed, setTyped] = useState<string | null>(null);
  const [picked, setPicked] = useState<"MODEL" | "LAST_TURNS" | null>(null);
  const method = picked ?? start;
  const text = typed ?? (method === "MODEL" ? model : lastTurns);
  const pick = (next: "MODEL" | "LAST_TURNS"): void => { setPicked(next); setTyped(null); };
  return <section className="chat-summary" data-testid="chat-summary-draft" aria-label={t("chat.summary.draft")}>
    <header><strong>{t("chat.summary.draft")}</strong> <span className="product-badge" title={t("chat.unverified.help")}>{t("chat.unverified")}</span></header>
    <p className="control-muted">{t("chat.summary.draft.detail")}</p>
    {writing ? <p role="status">{t("chat.summary.writing")}</p> : <>
      {method === "LAST_TURNS" && <p className="control-muted">{t("chat.summary.isLastTurns")}</p>}
      <label className="chat-field">{t("chat.summary.text")}<textarea className="control-input" name="summary" rows={10} maxLength={SUMMARY_MAX} value={text} onChange={(event) => setTyped(event.target.value)} /></label>
      <div className="product-actions">
        <button className="control-button product-primary" type="button" disabled={busy || !text.trim()} onClick={() => onUse(text.trim(), method)}>{t("chat.summary.use")}</button>
        {method === "MODEL" && lastTurns && <button className="control-button" type="button" disabled={busy} onClick={() => pick("LAST_TURNS")}>{t("chat.summary.toLastTurns")}</button>}
        {method === "LAST_TURNS" && model && <button className="control-button" type="button" disabled={busy} onClick={() => pick("MODEL")}>{t("chat.summary.toModel")}</button>}</div></>}
  </section>;
}

export function UsedSummary({ carrier, onOpen }: { carrier: ChatMessage; onOpen: (conversationId: string) => void }): ReactElement {
  const t = useT();
  const { method, edited, model, from, from_title: title } = carrier.context;
  return <section className="chat-summary" data-testid="chat-summary" aria-label={t("chat.summary")}>
    <header><strong>{t("chat.summary")}</strong> <span className="product-badge" title={t("chat.unverified.help")}>{t("chat.unverified")}</span></header>
    <MarkdownPreview source={carrier.content} />
    <small className="control-muted">{method === "MODEL" ? t("chat.summary.byModel", { model: model ?? "—" }) : t("chat.summary.byLastTurns")}
      {edited && <> {t("chat.summary.edited")}</>}</small>
    {from && <div className="product-actions"><button className="control-button" type="button" onClick={() => onOpen(from)}>{t("chat.summary.open", { title: title ?? "" })}</button></div>}
  </section>;
}
