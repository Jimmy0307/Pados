// SPDX-License-Identifier: AGPL-3.0-only
// Accept or reject one verified result with the person's own key. It names exactly what is decided, and when a key cannot
// be used yet it says why and leads to the step that is missing.
import type { ReactElement } from "react";
import { isSessionAuth } from "./control-auth";
import { useT } from "./i18n";
import { decideResult, decisionBlock, listKeys, localhostHref, thisBrowser, type KeyBlock, type KeyList, type ResultAction } from "./keys-api";
import { useLoad } from "./product-load";
import { Blocked, Loading } from "./product-ui";
import { routeHash } from "./router";
import { useAction, WorkFailed, type Access } from "./work-ui";

/** The reason why no key can be used here, with the one link that helps. */
export function KeyBlocked({ block, list }: { block: KeyBlock; list: KeyList | null }): ReactElement {
  const t = useT();
  const away = block === "LOCALHOST" && list;
  return <div data-testid="key-blocked" data-block={block}><Blocked message={t(`keys.block.${block}`)} next={t(`keys.block.${block}.next`)}>
    {away && <a className="control-button product-primary" href={localhostHref(list, window.location)}>{t("keys.openLocalhost")}</a>}
    {["PAIR", "NO_KEY", "NONE_CONFIRMED"].includes(block) && <a className="control-button product-primary" href={routeHash({ page: "identity" })}>{t(block === "PAIR" ? "keys.openPairing" : "keys.openKeys")}</a>}
  </Blocked></div>;
}

type ResultDecisionProps = Access & { result: { id: string; digest: string; title: string }; onDone: () => void };

export function ResultDecision({ auth, onSessionLost, result, onDone }: ResultDecisionProps): ReactElement {
  const t = useT();
  const paired = isSessionAuth(auth);
  const keys = useLoad(paired ? () => listKeys(auth) : null, [auth, paired], onSessionLost);
  const action = useAction(onSessionLost);
  if (paired && !keys.data) return keys.error ? <WorkFailed error={keys.error} onRetry={keys.reload} /> : <Loading />;
  const list = paired ? keys.data : null;
  const block = decisionBlock(list, thisBrowser());
  if (block) return <KeyBlocked block={block} list={list} />;
  const decide = (verb: ResultAction): void => {
    if (!window.confirm(t(`keys.ask.${verb}`, { title: result.title, digest: result.digest.slice(0, 16) }))) return;
    void action.run(async () => { await decideResult(auth, result, verb); }).then((done) => { if (done) onDone(); });
  };
  return <div data-testid="result-decision">
    <p className="control-muted">{t("keys.decide.help")}</p>
    <p className="control-muted">{t("keys.decide.digest")} <code className="work-command">{result.digest}</code></p>
    {Boolean(action.error) && <WorkFailed error={action.error} onRetry={() => { action.clear(); onDone(); }} />}
    {action.busy && <Loading label={t("keys.decide.busy")} />}
    <div className="product-actions">
      <button className="control-button product-primary" type="button" disabled={action.busy} onClick={() => decide("APPROVE")}>{t("keys.accept")}</button>
      <button className="control-button" type="button" disabled={action.busy} onClick={() => decide("REJECT")}>{t("keys.reject")}</button>
    </div>
  </div>;
}
