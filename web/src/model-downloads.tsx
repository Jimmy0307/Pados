// SPDX-License-Identifier: AGPL-3.0-only
// Downloading a model. The publisher's size and licence are shown first and a person confirms exactly that. A paired
// browser may not start one, so it gets the command. A downloaded model is not yet measured or authorized.
import { useEffect, useState, type ReactElement } from "react";
import { reasonKey } from "./chat-view";
import { Command } from "./command-text";
import { isOperatorAuth, type ControlAuth } from "./control-auth";
import { useT } from "./i18n";
import { useFormatDate } from "./i18n/page-locale";
import { cancelDownload, listDownloads, offerDownload, pullCommand, startDownload, wantedFrom, type Download, type DownloadOffer, type Wanted } from "./model-downloads-api";
import { useLoad } from "./product-load";
import { Failed, Section } from "./product-ui";
import { shortDigest } from "./providers-view";
import { formatBytes } from "./resources";

const REFRESH_MS = 1_500;

export function ModelDownloads({ auth, onDone }: { auth: ControlAuth; onDone: () => void }): ReactElement {
  const t = useT();
  const operator = isOperatorAuth(auth);
  const list = useLoad(() => listDownloads(auth), [auth], undefined, { keep: true });
  const [source, setSource] = useState("");
  const [sha, setSha] = useState("");
  const [seen, setSeen] = useState<{ wanted: Wanted; offer: DownloadOffer } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const rows = list.data?.downloads ?? [];
  const running = rows.some((item) => item.state === "RUNNING");
  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(list.reload, REFRESH_MS);
    return () => { window.clearInterval(timer); onDone(); };
  }, [running]);
  const wanted = wantedFrom(source, sha);
  async function act(work: () => Promise<void>): Promise<void> {
    setBusy(true);
    setError(null);
    try { await work(); } catch (failure) { setError(failure); } finally { setBusy(false); }
  }
  const look = (what: Wanted) => act(async () => { setSeen(null); setSeen({ wanted: what, offer: (await offerDownload(auth, what)).offer }); });
  const start = () => act(async () => { if (seen) { await startDownload(auth, seen.wanted, seen.offer.offer_id); setSeen(null); list.reload(); } });
  const again = (item: Download): Wanted => item.kind === "OLLAMA" ? { model: item.name } : { url: item.source, sha256: item.digest.replace(/^sha256:/, "") };
  const command = pullCommand(wanted);
  return <Section title={t("download.title")} testId="model-downloads">
    <p className="control-muted">{t("download.detail")}</p>
    <form className="provider-form" onSubmit={(event) => { event.preventDefault(); if (operator && wanted) void look(wanted); }}>
      <label>{t("download.source")}<input className="control-input" name="download-source" autoComplete="off" maxLength={2000} value={source} onChange={(event) => { setSource(event.target.value); setSeen(null); }} />
        <small>{t("download.source.help")}</small></label>
      {wanted && "url" in wanted && <label>{t("download.sha")}<input className="control-input" name="download-sha" autoComplete="off" maxLength={80} value={sha} onChange={(event) => { setSha(event.target.value); setSeen(null); }} />
        <small>{t("download.sha.help")}</small></label>}
      {operator && <button className="control-button" type="submit" disabled={busy || !wanted}>{t(busy ? "download.asking" : "download.ask")}</button>}
    </form>
    {!operator && <p className="control-muted" data-testid="download-operator-only">{t("download.operatorOnly")}</p>}
    {!operator && command && <Command text={command} />}
    {Boolean(error) && <Failed error={error} />}
    {seen && <Offer offer={seen.offer} busy={busy} onStart={() => void start()} onClose={() => setSeen(null)} />}
    {Boolean(list.error) && <Failed error={list.error} onRetry={list.reload} />}
    {rows.map((item) => <Row key={item.id} item={item} operator={operator} busy={busy} onCancel={() => void act(async () => { await cancelDownload(auth, item.id); list.reload(); })}
      onResume={() => void look(again(item))} />)}
  </Section>;
}

export function Offer({ offer, busy, onStart, onClose }: { offer: DownloadOffer; busy: boolean; onStart: () => void; onClose: () => void }): ReactElement {
  const t = useT();
  const [agreed, setAgreed] = useState(false);
  const { disk } = offer;
  const tight = disk.enough === false;
  return <div className="product-waiting" data-testid="download-offer"><strong>{offer.name}</strong>
    <ul className="chat-list">
      <li>{disk.free_bytes === null ? t("download.offer.sizeOnly", { size: formatBytes(offer.size_bytes) })
        : t("download.offer.size", { size: formatBytes(offer.size_bytes), needed: formatBytes(disk.needed_bytes), free: formatBytes(disk.free_bytes) })}</li>
      <li>{t("download.offer.source")}: <code>{offer.source}</code></li>
      <li>{t("download.offer.licence")}: {offer.licence ?? t("download.offer.noLicence")}
        {offer.licence_text && <details><summary>{t("download.offer.licenceText")}</summary><pre className="product-pre">{offer.licence_text}</pre></details>}</li>
      <li><code>{shortDigest(offer.digest)}</code> {t(`download.digest.${offer.digest_basis}`)}</li>
      {offer.has_projector && <li>{t("download.offer.projector")}</li>}</ul>
    {tight ? <p className="control-error" role="alert">{t("error.NOT_ENOUGH_DISK_SPACE")}</p>
      : <label className="chat-check"><input type="checkbox" checked={agreed} onChange={(event) => setAgreed(event.target.checked)} /> {t("download.agree")}</label>}
    <div className="product-actions"><button className="control-button product-primary" type="button" disabled={!agreed || busy || tight} onClick={onStart}>{t("download.start")}</button>
      <button className="control-button" type="button" onClick={onClose}>{t("cloud.close")}</button></div></div>;
}

function Row({ item, operator, busy, onCancel, onResume }: { item: Download; operator: boolean; busy: boolean; onCancel: () => void; onResume: () => void }): ReactElement {
  const t = useT();
  const formatDate = useFormatDate();
  const part = item.size_bytes ? Math.floor(100 * item.done_bytes / item.size_bytes) : 0;
  const tone = item.state === "DONE" ? "ok" : item.state === "FAILED" ? "error" : "unknown";
  return <div className="control-row product-row" data-testid={`download-${item.id}`} data-state={item.state}>
    <div><strong>{item.name}</strong><small>{t("download.progress", { done: formatBytes(item.done_bytes), size: formatBytes(item.size_bytes), part })} · {formatDate(item.updated_at)}</small>
      {item.state === "RUNNING" && <progress max={100} value={part} aria-label={item.name} />}
      {item.code && item.state !== "CANCELLED" && <small>{t(reasonKey(item.code))} <code>{item.code}</code></small>}
      {item.state === "DONE" && <small>{t(item.kind === "OLLAMA" ? "download.done.OLLAMA" : "download.done.GGUF_FILE")}</small>}</div>
    <span className={`control-status control-status-${tone}`}>{t(`download.state.${item.state}`)}</span>
    {operator && item.state === "RUNNING" && <button className="control-button" type="button" disabled={busy} onClick={onCancel}>{t("download.cancel")}</button>}
    {operator && item.state !== "RUNNING" && item.state !== "DONE" && <button className="control-button" type="button" disabled={busy} onClick={onResume}>{t("download.resume")}</button>}
  </div>;
}
