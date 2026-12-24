// SPDX-License-Identifier: AGPL-3.0-only
// The offer to send one question to a cloud model when no model on this computer can answer it. It shows who gets what
// and what it can cost. Each approval covers one question and is written to the audit log; the server checks again.
import { useState, type ReactElement } from "react";
import type { CloudOffer, CloudOffers } from "./ai-options-api";
import { amount, reasonKey } from "./chat-view";
import { hasMessage, useT } from "./i18n";

function Cost({ cost }: { cost: CloudOffer["cost"] }): ReactElement {
  const t = useT();
  const limit = cost.limit === null ? t("spending.noLimit") : `${cost.limit_currency ?? ""} ${amount(cost.limit)}`;
  return <>
    <li>{cost.most === null || cost.likely === null ? t("cloud.cost.unknown") : t("cloud.cost", { currency: cost.currency ?? "", likely: amount(cost.likely), most: amount(cost.most) })}</li>
    <li>{t("cloud.limit", { month: cost.month, limit })}{cost.used !== null && ` · ${t("cloud.used", { currency: cost.currency ?? "", used: amount(cost.used) })}`}</li></>;
}

function Offer({ offer, busy, onApprove }: { offer: CloudOffer; busy: boolean; onApprove: () => void }): ReactElement {
  const t = useT();
  const [agreed, setAgreed] = useState(false);
  const { leaves } = offer;
  return <div className="product-waiting" data-testid={`cloud-offer-${offer.provider_id}`}>
    <strong>{offer.model} · {offer.provider_name}</strong>
    <ul className="chat-list">
      <li>{t("cloud.destination")}: <code>{offer.destination}</code></li>
      <li>{t("cloud.leaves", { turns: leaves.earlier_turns, tokens: leaves.estimated_tokens })}</li>
      {leaves.summary && <li>{t("cloud.summary")}</li>}
      <li>{leaves.documents.length ? t("cloud.documents", { names: leaves.documents }) : t("cloud.documents.none")}</li>
      {Boolean(leaves.pictures?.length) && <li data-testid="cloud-pictures">{t("cloud.pictures", { names: (leaves.pictures ?? []).map((item) => item.made_by ? `${item.name} (${t("picture.madeBy", { model: item.made_by.model })})` : item.name) })}</li>}
      <li>{t("cloud.level", { level: offer.classification.project, highest: offer.classification.highest_that_may_leave })}</li>
      <Cost cost={offer.cost} /></ul>
    {offer.cost.refusal ? <p className="control-error" role="alert">{t(reasonKey(offer.cost.refusal))} <code>{offer.cost.refusal}</code></p>
      : <><label className="chat-check"><input type="checkbox" checked={agreed} onChange={(event) => setAgreed(event.target.checked)} /> {t("cloud.agree")}</label>
        <button className="control-button" type="button" disabled={!agreed || busy} onClick={onApprove}>{t("cloud.send")}</button></>}
  </div>;
}

export type CloudPanelProps = { found: CloudOffers; busy: boolean; onApprove: (offer: CloudOffer) => void; onClose: () => void };

export function CloudPanel({ found, busy, onApprove, onClose }: CloudPanelProps): ReactElement {
  const t = useT();
  const words = (code: string) => { const key = `cloud.reason.${code}`; return hasMessage(key) ? t(key) : code; };
  return <section className="control-card" data-testid="cloud-panel" aria-label={t("cloud.title")}>
    <h3>{t("cloud.title")}</h3>
    {found.reasons.length > 0 && <p>{t("cloud.why", { reasons: found.reasons.map(words) })}</p>}
    {found.refusal && <p data-testid="cloud-refusal">{t(reasonKey(found.refusal))} <code>{found.refusal}</code></p>}
    {found.offers.map((offer) => <Offer key={offer.offer_id} offer={offer} busy={busy} onApprove={() => onApprove(offer)} />)}
    <p className="control-muted">{t("cloud.once")}</p>
    <button className="control-button" type="button" onClick={onClose}>{t("cloud.close")}</button>
  </section>;
}
