// SPDX-License-Identifier: AGPL-3.0-only
// The Control Center's view of this browser's identity: who it is paired as, pairing it with a code from
// `pados device pair`, logging out, the paired devices, and the control token kept as the fallback. The session's
// CSRF token is held in this hook's state (page memory) only. When a session exists the token box is not shown; when
// pairing is off, unavailable or not done yet, the control token path stays exactly as it was.
import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactElement } from "react";
import { ControlTokenPanel } from "./control-actions";
import { hasControlAuth, type ControlAuth } from "./control-auth";
import { HttpError } from "./http";
import { useT } from "./i18n";
import { message, say, type Message } from "./i18n/message";
import { RichText, useFormatDate } from "./i18n/page-locale";
import { pageHref } from "./page-links";
import { PairingCodeForm } from "./pairing-code-form";
import { takePairingCode } from "./pairing-link";
import { SsoPanel } from "./sso-panel";
import {
  PAIR_COMMAND,
  confirmAndRevoke,
  defaultDeviceLabel,
  identityFailure,
  identityStatusText,
  isCompletePairingCode,
  isSessionLost,
  listDevices,
  loadIdentityView,
  logout as logoutRequest,
  normalizePairingCode,
  pair as pairRequest,
  pairFailure,
  sessionEndedNotice,
  DEVICE_LABEL_MAX_LENGTH,
  type Device,
  type IdentityProvider,
  type IdentityView,
} from "./identity";

export type Identity = {
  view: IdentityView;
  notice: Message | null;
  refresh: (notice?: Message | null) => Promise<void>;
  /** Resolves to an operator-facing failure message, or null when this browser is now paired. */
  pair: (code: string, label: string) => Promise<Message | null>;
  logout: () => Promise<Message | null>;
  /** A control or identity call said the session is gone or refused: show why and read the session again. */
  sessionLost: (error: unknown) => void;
};

export function useIdentity(): Identity {
  const [view, setView] = useState<IdentityView>({ phase: "loading" });
  const [notice, setNotice] = useState<Message | null>(null);
  const current = useRef<IdentityView>(view);
  const sequence = useRef(0);
  const mounted = useRef(true);
  // Only when the Start menu entry opened this page. Taken before the first effect: the router then writes its own address.
  const [code] = useState(() => takePairingCode());

  const apply = useCallback((next: IdentityView) => { current.current = next; setView(next); }, []);

  const refresh = useCallback(async (explicit?: Message | null) => {
    const ticket = ++sequence.current;  // a late answer to an earlier read is dropped
    const next = await loadIdentityView();
    if (!mounted.current || ticket !== sequence.current) return;
    const ended = sessionEndedNotice(current.current, next);
    // A session that could not be checked (no answer) is not a session that ended: keep it; its writes report for
    // themselves. Only an answer from the server (none, off, or another session) replaces it.
    if (!(next.phase === "unavailable" && current.current.phase === "paired")) apply(next);
    else if (explicit === undefined) return;
    if (explicit !== undefined) setNotice(explicit);
    else if (ended) setNotice(ended);
  }, [apply]);

  const pair = useCallback(async (code: string, label: string): Promise<Message | null> => {
    try {
      const session = await pairRequest(code, label);
      if (!mounted.current) return null;
      const previous = current.current;
      sequence.current += 1;  // a read that started before pairing must not undo it
      apply({ phase: "paired", session, providers: previous.phase === "unpaired" ? previous.providers : [] });
      setNotice(null);
      void refresh(null);  // the server's own view (idle expiry) replaces the pairing answer
      return null;
    } catch (error) {
      const failure = message((t) => pairFailure(error, t));
      // An unknown outcome may have paired this browser; a disabled server changes what the page offers.
      if (error instanceof HttpError && (error.outcome === "WRITE_OUTCOME_UNKNOWN" || isSessionLost(error))) void refresh();
      return failure;
    }
  }, [apply, refresh]);

  useEffect(() => {
    mounted.current = true;
    void refresh().then(async () => {  // restores a paired session on every load of the page
      if (!code || !mounted.current || current.current.phase !== "unpaired") return;
      const failure = await pair(code, "");
      if (failure && mounted.current) setNotice(failure);
    });
    return () => { mounted.current = false; };
  }, [code, refresh, pair]);

  const logout = useCallback(async (): Promise<Message | null> => {
    const active = current.current;
    if (active.phase !== "paired") return null;
    try {
      await logoutRequest(active.session);
      sequence.current += 1;  // the session is gone whatever an earlier read says
      apply({ phase: "unpaired", providers: active.providers });
      await refresh(say("pair.loggedOut"));
      return null;
    } catch (error) {
      const failure = message((t) => identityFailure(error, t));
      if (isSessionLost(error) || (error instanceof HttpError && error.outcome === "WRITE_OUTCOME_UNKNOWN")) void refresh(failure);
      return failure;
    }
  }, [refresh]);

  const sessionLost = useCallback((error: unknown) => {
    const failure = message((t) => identityFailure(error, t));
    setNotice(failure);  // shown at once, even if a later read takes over the refresh
    void refresh(failure);
  }, [refresh]);

  return { view, notice, refresh, pair, logout, sessionLost };
}

/** The status line: "Paired as <label> (device <id>), expires <time>" or "Not paired". */
export function IdentityStatus({ view }: { view: IdentityView }): ReactElement {
  const t = useT();
  const formatDate = useFormatDate();
  const idle = view.phase === "paired" && view.session.idleExpiresAt
    ? <small>{t("pair.status.idle", { time: formatDate(view.session.idleExpiresAt) })}</small> : null;
  return <p className="control-identity-status" role="status">{identityStatusText(view, formatDate, t)}{idle}</p>;
}

export function PairForm({ onPair }: { onPair: (code: string, label: string) => Promise<Message | null> }): ReactElement {
  const t = useT();
  const [code, setCode] = useState("");
  const [label, setLabel] = useState("");
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<Message | null>(null);
  async function submit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    if (busy || !isCompletePairingCode(code)) return;
    setBusy(true);
    setFailure(null);
    const refused = await onPair(code, label);
    setBusy(false);
    if (refused) setFailure(refused);
    else { setCode(""); setLabel(""); }
  }
  return <form className="control-form control-pair" aria-label={t("pair.title")} onSubmit={(event) => void submit(event)}>
    <h3>{t("pair.title")}</h3>
    <p className="control-muted"><RichText text={t("pair.help")} parts={{ command: <code>{PAIR_COMMAND}</code> }} /></p>
    <label>{t("pair.code")}
      <input className="control-input" name="pairing-code" placeholder="XXXXX-XXXXX" autoComplete="off" spellCheck={false}
        autoCapitalize="characters" maxLength={11} value={code} onChange={(event) => setCode(normalizePairingCode(event.target.value))} /></label>
    <label>{t("pair.label")}
      <input className="control-input" name="device-label" placeholder={defaultDeviceLabel()} autoComplete="off"
        maxLength={DEVICE_LABEL_MAX_LENGTH} value={label} onChange={(event) => setLabel(event.target.value)} /></label>
    <button className="control-button" type="submit" disabled={busy || !isCompletePairingCode(code)}>{busy ? t("pair.busy") : t("pair.submit")}</button>
    {failure && <p className="control-error" role="alert">{failure.render(t)}</p>}
  </form>;
}

function Providers({ providers }: { providers: IdentityProvider[] }): ReactElement | null {
  const t = useT();
  if (!providers.length) return null;
  // A pointer only: the sign-in links, the return message and the signed-in actor live in the SSO section of the
  // "This browser & devices" page (sso-panel.tsx).
  return <div className="control-providers"><p className="control-muted"><RichText
    text={t("pair.sso")} parts={{ providers: providers.map((provider) => provider.label).join(", "), page: <strong>{t("device.title")}</strong> }} /></p></div>;
}

type AccessProps = { identity: Identity; controlValue: string; onControlValue: (value: string) => void };

/** Shown above every page that can make a change: the session if there is one, else pairing and the token. */
export function ControlAccessPanel({ identity, controlValue, onControlValue }: AccessProps): ReactElement {
  const t = useT();
  const { view, notice } = identity;
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<Message | null>(null);
  const noticeLine = notice ? <p className="control-error" role="alert">{notice.render(t)}</p> : null;
  async function logout(): Promise<void> {
    setBusy(true);
    setFailure(await identity.logout());
    setBusy(false);
  }
  if (view.phase === "loading") return <section className="control-card control-access"><IdentityStatus view={view} /></section>;
  if (view.phase === "paired") {
    return <section className="control-card control-access" aria-label={t("pair.section")}>
      <div className="control-row"><IdentityStatus view={view} />
        <button className="control-button" type="button" disabled={busy} onClick={() => void logout()}>{t("pair.logout")}</button></div>
      <p className="control-muted">{t("pair.inUse")}</p>
      {(failure || notice) && <p className="control-error" role="alert">{(failure ?? notice)?.render(t)}</p>}
    </section>;
  }
  if (view.phase === "unpaired") {
    return <section className="control-card control-access" aria-label={t("pair.section")}>
      <IdentityStatus view={view} />
      {noticeLine}
      <PairForm onPair={identity.pair} />
      <Providers providers={view.providers} />
      <details className="control-token-fallback" open={Boolean(controlValue)}>
        <summary>{t("pair.useToken")}</summary>
        <p className="control-muted">{t("pair.useToken.help")}</p>
        <ControlTokenPanel controlValue={controlValue} onChange={onControlValue} />
      </details>
    </section>;
  }
  // Pairing is off or unavailable: today's control token path, unchanged, with a word on how to turn pairing on.
  return <>
    {view.phase === "disabled"
      ? <p className="control-muted" role="note">{t("pair.off")}</p>
      : <p className="control-muted" role="note">{view.reason.render(t)}</p>}
    {noticeLine}
    <ControlTokenPanel controlValue={controlValue} onChange={onControlValue} />
  </>;
}

export function DeviceList({ devices, busy, onRevoke }: { devices: Device[]; busy: boolean; onRevoke: (device: Device) => void }): ReactElement {
  const t = useT();
  const formatDate = useFormatDate();
  if (!devices.length) return <p className="control-muted">{t("devices.none")}</p>;
  return <div className="control-table-wrap" tabIndex={0}><table className="control-table" aria-label={t("devices.table")}>
    <thead><tr><th>{t("devices.col.device")}</th><th>{t("devices.col.paired")}</th><th>{t("devices.col.lastSeen")}</th><th>{t("devices.col.state")}</th><th /></tr></thead>
    <tbody>{devices.map((device) => <tr key={device.deviceId}>
      <td><strong>{device.deviceLabel}</strong>{device.current && <span className="control-status control-status-ok"> {t("devices.current")}</span>}<small>{device.deviceId}</small></td>
      <td>{formatDate(device.pairedAt)}</td>
      <td>{formatDate(device.lastSeenAt)}</td>
      <td>{device.revokedAt ? t("devices.revokedAt", { time: formatDate(device.revokedAt) }) : t("devices.active")}</td>
      <td>{!device.revokedAt && <button className="control-button" type="button" disabled={busy} onClick={() => onRevoke(device)}>{t("devices.revoke")}</button>}</td>
    </tr>)}</tbody>
  </table></div>;
}

type DevicesProps = { auth: ControlAuth; onSessionLost: (error: unknown) => void; onCurrentRevoked: () => void };

export function DevicesPanel({ auth, onSessionLost, onCurrentRevoked }: DevicesProps): ReactElement {
  const t = useT();
  const [devices, setDevices] = useState<Device[] | null>(null);
  const [notice, setNotice] = useState<Message | null>(null);
  const [busy, setBusy] = useState(false);
  const [generation, setGeneration] = useState(0);
  const usable = hasControlAuth(auth);
  useEffect(() => {
    if (!usable) return;
    let live = true;  // a late answer for an earlier session or token is dropped
    listDevices(auth).then((result) => { if (live) { setDevices(result); setNotice(null); } })
      .catch((error: unknown) => {
        if (!live) return;
        setNotice(message((translate) => identityFailure(error, translate)));
        if (isSessionLost(error)) onSessionLost(error);
      });
    return () => { live = false; };
  }, [auth, usable, generation, onSessionLost]);
  async function revoke(device: Device): Promise<void> {
    setBusy(true);
    try {
      if (await confirmAndRevoke(auth, device, (text) => window.confirm(text), t) === "cancelled") return;
      setNotice(say("devices.revoked", { label: device.deviceLabel, device: device.deviceId }));
      if (device.current) onCurrentRevoked();
      else setGeneration((value) => value + 1);
    } catch (error) {
      setNotice(message((translate) => translate("devices.revokeFailed", { reason: identityFailure(error, translate) })));
      if (isSessionLost(error)) onSessionLost(error);
      else if (error instanceof HttpError && (error.code === "DEVICE_NOT_FOUND" || error.outcome === "WRITE_OUTCOME_UNKNOWN")) {
        setGeneration((value) => value + 1);
      }
    } finally {
      setBusy(false);
    }
  }
  return <section className="control-card" aria-label={t("devices.title")}><div className="control-row"><h2>{t("devices.title")}</h2>
    {usable && <button className="control-button" type="button" disabled={busy} onClick={() => setGeneration((value) => value + 1)}>{t("devices.reload")}</button>}</div>
    <p className="control-muted">{t("devices.help")}</p>
    {!usable && <p className="control-muted">{t("devices.needAuth")}</p>}
    {usable && !devices && !notice && <p className="control-muted" role="status">{t("devices.loading")}</p>}
    {usable && devices && <DeviceList devices={devices} busy={busy} onRevoke={(device) => void revoke(device)} />}
    {notice && <p role="status">{notice.render(t)}</p>}
  </section>;
}

/** The "This browser" page: status, pairing, the token fallback, the devices, and what a session never does. */
export function IdentityPage({ identity, auth, controlValue, onControlValue }: AccessProps & { auth: ControlAuth }): ReactElement {
  const t = useT();
  const { view } = identity;
  const devicesOffered = view.phase === "paired" || view.phase === "unpaired";
  return <>
    <ControlAccessPanel identity={identity} controlValue={controlValue} onControlValue={onControlValue} />
    <SsoPanel />
    {devicesOffered && <DevicesPanel auth={auth} onSessionLost={identity.sessionLost}
      onCurrentRevoked={() => void identity.refresh(say("pair.currentRevoked"))} />}
    {devicesOffered && <PairingCodeForm />}
    <p className="control-muted"><RichText text={t("pair.limits")} parts={{
      console: <a href={pageHref("remote", import.meta.env.BASE_URL, { view: "actions" })}>{t("remoteConsole")}</a>,
      command: <code>{PAIR_COMMAND}</code>,
    }} /></p>
  </>;
}
