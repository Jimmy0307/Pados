// SPDX-License-Identifier: AGPL-3.0-only
// Installing the optional model behind search by meaning. Size, sources, licences and hashes are shown first and a person
// accepts exactly these. A paired browser may watch, but only the control token starts or cancels, as for every download.
import { useEffect, useState, type ReactElement } from "react";
import { reasonKey } from "./chat-view";
import { isOperatorAuth, type ControlAuth } from "./control-auth";
import { useT } from "./i18n";
import { cancelEmbeddingInstall, installEmbeddingModel, type EmbeddingModel, type InstallOffer, type Installation } from "./local-models-api";
import { Failed } from "./product-ui";
import { formatBytes } from "./resources";

const REFRESH_MS = 1_500;
type Props = { auth: ControlAuth; found: EmbeddingModel; onReload: () => void; onDone: () => void };

export function EmbeddingInstall({ auth, found, onReload, onDone }: Props): ReactElement {
  const t = useT();
  const operator = isOperatorAuth(auth);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const { install, offer } = found;
  const running = install?.state === "RUNNING";
  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(onReload, REFRESH_MS);
    return () => { window.clearInterval(timer); onDone(); };
  }, [running]);
  async function act(work: () => Promise<unknown>, after: () => void = () => undefined): Promise<void> {
    setBusy(true);
    setError(null);
    try { await work(); after(); } catch (failure) { setError(failure); } finally { setBusy(false); onReload(); }
  }
  return <div data-testid="embedding-install">
    {install && install.state !== "DONE" && <InstallState item={install} />}
    {operator && running && <button className="control-button" type="button" disabled={busy} onClick={() => void act(() => cancelEmbeddingInstall(auth))}>{t("download.cancel")}</button>}
    {operator && !running && offer && offer.download_bytes + offer.unfinished_bytes > 0
      && <InstallStart offer={offer} busy={busy} onStart={() => void act(() => installEmbeddingModel(auth, offer.offer_id), onDone)} />}
    {!operator && <p className="control-muted" data-testid="embedding-operator-only">{t("download.operatorOnly")}</p>}
    {Boolean(error) && <Failed error={error} />}
  </div>;
}

export function InstallStart({ offer, busy, onStart }: { offer: InstallOffer; busy: boolean; onStart: () => void }): ReactElement {
  const t = useT();
  const [agreed, setAgreed] = useState(false);
  const { disk } = offer;
  const tight = disk.enough === false;
  return <>
    {disk.free_bytes !== null && <p>{t("embedding.install.room", { needed: formatBytes(disk.needed_bytes), free: formatBytes(disk.free_bytes) })}</p>}
    {offer.unfinished_bytes > 0 && <p>{t("embedding.install.unfinished", { size: formatBytes(offer.unfinished_bytes) })}</p>}
    {tight ? <p className="control-error" role="alert">{t("error.NOT_ENOUGH_DISK_SPACE")}</p>
      : <label className="chat-check"><input type="checkbox" checked={agreed} onChange={(event) => setAgreed(event.target.checked)} /> {t("embedding.install.agree")}</label>}
    <div className="product-actions"><button className="control-button product-primary" type="button" disabled={!agreed || busy || tight} onClick={onStart}>{t(offer.unfinished_bytes > 0 ? "download.resume" : "embedding.install.start")}</button></div>
  </>;
}

function InstallState({ item }: { item: Installation }): ReactElement {
  const t = useT();
  const part = item.size_bytes ? Math.floor(100 * item.done_bytes / item.size_bytes) : 0;
  return <div role="status" data-state={item.state}>
    <p><span className={`control-status control-status-${item.state === "FAILED" ? "error" : "unknown"}`}>{t(`download.state.${item.state}`)}</span> {t("download.progress", { done: formatBytes(item.done_bytes), size: formatBytes(item.size_bytes), part })}</p>
    {item.state === "RUNNING" && <progress max={100} value={part} aria-label={t("embedding.install.start")} />}
    {item.state === "RUNNING" && item.done_bytes >= item.size_bytes && <p className="control-muted">{t("embedding.install.checking")}</p>}
    {item.code && <p>{t(reasonKey(item.code))} <code>{item.code}</code></p>}
  </div>;
}
