// SPDX-License-Identifier: AGPL-3.0-only
// 裝置 (Devices): the owner's other computers, what each can do, and the work sent to them. Adding and authorizing need a
// person at the terminal of this computer; the page shows the commands and never a weaker way.
import { useEffect, useState, type ReactElement, type ReactNode } from "react";
import { hasControlAuth, type ControlAuth } from "./control-auth";
import { authorizeCommand, cancelWork, checkDevice, gib, listDevices, revokeDevice, type Device, type DevicesView, type DeviceWork } from "./devices-api";
import { useT, type MessageKey } from "./i18n";
import { useFormatDate } from "./i18n/page-locale";
import { listProjects } from "./product-api";
import { useLoad } from "./product-load";
import { Disabled, Empty, Failed, Loading, Section } from "./product-ui";
import { codeWords } from "./status-label";
import { codeText, PageTitle, useAction } from "./work-ui";

type Access = { auth: ControlAuth; onSessionLost?: (error: unknown) => void };
type Names = ReadonlyMap<string, string>;
const REFRESH_MS = 15_000;
const OK_STATES = new Set(["ONLINE", "BUSY"]);
export const deviceTone = (state: string): string => OK_STATES.has(state) ? "ok" : state === "STALE" || state === "UNKNOWN" || state === "DEGRADED" ? "warning" : "error";

export function DevicesPage({ auth, onSessionLost }: Access): ReactElement {
  const t = useT();
  const allowed = hasControlAuth(auth);
  const found = useLoad(allowed ? () => listDevices(auth) : null, [auth, allowed], onSessionLost, { keep: true });
  const projects = useLoad(allowed ? () => listProjects(auth) : null, [auth, allowed], onSessionLost);
  const { reload } = found;
  useEffect(() => {
    if (!allowed) return undefined;
    const timer = window.setInterval(reload, REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [allowed, reload]);
  if (!allowed) return <Disabled reason={t("auth.required")} />;
  const names: Names = new Map<string, string>((projects.data?.projects ?? []).map((project) => [project.id, project.name]));
  return <>
    <PageTitle title="compute.title" detail="compute.detail" onRefresh={reload} />
    {found.loading && !found.data && <Loading />}
    {Boolean(found.error) && <Failed error={found.error} onRetry={reload} />}
    {found.data && <DevicesBody view={found.data} auth={auth} names={names} onChanged={reload} onSessionLost={onSessionLost} />}
  </>;
}

type DevicesBodyProps = Access & { view: DevicesView; names: Names; onChanged: () => void };

export function DevicesBody({ view, auth, names, onChanged, onSessionLost }: DevicesBodyProps): ReactElement {
  const t = useT();
  const shared = { auth, names, onChanged, onSessionLost };
  return <>
    {view.devices.length === 0 && <Empty messageKey="compute.empty" />}
    {view.devices.map((device) => <DeviceCard key={device.node_id} device={device} {...shared} />)}
    <Section title={t("compute.work")} testId="device-work">
      <WorkList work={view.work} waitSeconds={view.wait_seconds} auth={auth} onChanged={onChanged} onSessionLost={onSessionLost} /></Section>
    <HowToAdd first={view.devices.length === 0} projectId={[...names.keys()][0]} />
  </>;
}

function Fact({ label, children }: { label: MessageKey; children: ReactNode }): ReactElement {
  const t = useT();
  return <div><dt>{t(label)}</dt><dd>{children}</dd></div>;
}

export function DeviceCard({ device, auth, names, onChanged, onSessionLost }: Omit<DevicesBodyProps, "view"> & { device: Device }): ReactElement {
  const t = useT();
  const date = useFormatDate();
  const action = useAction(onSessionLost);
  const when = (value: string | null): string => value ? date(value) : t("compute.never");
  const act = (work: () => Promise<unknown>): void => { void action.run(async () => { await work(); onChanged(); }); };
  const revoke = (): void => { if (window.confirm(t("compute.revoke.ask", { name: device.name ?? device.node_id }))) act(() => revokeDevice(auth, device.node_id)); };
  const measured = device.measured_resources;
  const projects = device.projects.map((id) => id === "*" ? t("compute.projects.all") : names.get(id) ?? id);
  return <section className="control-card product-section device-card" data-testid={`device-${device.node_id}`} aria-label={device.name ?? device.node_id}>
    <div className="control-row"><h2>{device.name ?? device.node_id}</h2>
      <span className={`control-status control-status-${deviceTone(device.state)}`} data-testid="device-state">{codeText(t, "compute.state", device.state)}</span></div>
    {device.state === "STALE" && <p className="work-note">{t("compute.stale")}</p>}
    {device.reasons.length > 0 && <p className="control-muted">{device.reasons.map((reason) => codeText(t, "compute.reason", reason)).join("、")}</p>}
    <dl className="control-details">
      <Fact label="compute.authorization">{t(device.authorized ? "compute.authorized" : "compute.notAuthorized")}{device.authorized && <> · {projects.join("、")} · {t("compute.highest", { level: device.highest_classification })}</>}</Fact>
      <Fact label="compute.lastSeen">{when(device.last_seen)}</Fact>
      <Fact label="compute.models">{device.models.length ? device.models.map((model) => `${model.model_id} (${codeWords(t, model.availability)})`).join("、") : t("compute.none")}</Fact>
      <Fact label="compute.capabilities">{device.capabilities.map((name) => codeWords(t, name)).join("、") || t("compute.none")}</Fact>
      <Fact label="compute.memory">{measured ? <>{t("compute.ram", { free: gib(measured.ram_available_mb), total: gib(measured.ram_total_mb) })}
        {measured.gpus.map((gpu) => <span key={gpu.name}> · {t("compute.vram", { name: gpu.name, free: gib(gpu.vram_free_mb), total: gib(gpu.vram_total_mb) })}</span>)}
        <small className="control-muted"> {t("compute.measuredAt", { at: when(measured.measured_at) })}</small></> : t("compute.notMeasured")}</Fact>
      <Fact label="compute.connection">{device.address} · {t(device.encrypted ? "compute.encrypted" : "compute.notEncrypted")}</Fact>
      {device.last_receipt && <Fact label="compute.receipt"><code>{device.last_receipt.receipt_hash.slice(0, 16)}</code> · {when(device.last_receipt.finished_at)}</Fact>}
    </dl>
    {!device.authorized && <div data-testid="device-authorize"><p>{t("compute.authorize.help")}</p>
      <Command text={authorizeCommand(device.node_id, [...names.keys()][0])} /></div>}
    {Boolean(action.error) && <Failed error={action.error} />}
    <div className="product-actions">
      <button className="control-button" type="button" disabled={action.busy} onClick={() => act(() => checkDevice(auth, device.node_id))}>{t("compute.check")}</button>
      {device.authorized && <button className="control-button" type="button" disabled={action.busy} onClick={revoke}>{t("compute.revoke")}</button>}</div>
  </section>;
}

type WorkListProps = Access & { work: readonly DeviceWork[]; waitSeconds: number; onChanged: () => void };

export function WorkList({ work, waitSeconds, auth, onChanged, onSessionLost }: WorkListProps): ReactElement {
  const t = useT();
  const date = useFormatDate();
  const action = useAction(onSessionLost);
  const cancel = (item: DeviceWork): void => { void action.run(async () => { await cancelWork(auth, item.work_id); onChanged(); }); };
  if (work.length === 0) return <Empty messageKey="compute.work.none" />;
  return <>{Boolean(action.error) && <Failed error={action.error} />}
    <ul className="map-plain">{work.map((item) => <li key={`${item.work_id}${item.node_id}${item.created_at}`} data-testid="device-job" data-state={item.state}>
      <strong>{codeText(t, "compute.job", item.state)}</strong> · {item.node_name} · {item.model_id} <small className="control-muted">{date(item.created_at)}</small>
      {item.state === "WAITING_DEVICE" && <p className="work-note" role="status">{t("compute.waiting", { minutes: Math.ceil(waitSeconds / 60) })}</p>}
      {item.code && <small> {codeText(t, "compute.reason", item.code)}</small>}
      {item.receipt_hash && <small> {t("compute.receipt")} <code>{item.receipt_hash.slice(0, 16)}</code></small>}
      {item.can_cancel && <button className="control-button" type="button" disabled={action.busy} onClick={() => cancel(item)}>{t("compute.cancel")}</button>}
    </li>)}</ul></>;
}

function Command({ text }: { text: string }): ReactElement {
  const t = useT();
  const [copied, setCopied] = useState(false);
  const copy = (): void => { void navigator.clipboard?.writeText(text).then(() => setCopied(true), () => setCopied(false)); };
  return <div className="model-command"><code>{text}</code>
    <button className="control-button" type="button" onClick={copy}>{t(copied ? "models.copied" : "models.copy")}</button></div>;
}

export function HowToAdd({ first, projectId }: { first: boolean; projectId?: string }): ReactElement {
  const t = useT();
  return <details className="control-card product-section" open={first} data-testid="device-add"><summary>{t("compute.add")}</summary>
    <ol className="product-steps">
      <li>{t("compute.add.install")}</li>
      <li>{t("compute.add.init")}<Command text='pados node init --name "Second computer" --address <its private address>' /></li>
      <li>{t("compute.add.serve")}<Command text="pados node serve" /></li>
      <li>{t("compute.add.add")}<Command text="pados node add" /></li>
      <li>{t("compute.add.authorize")}<Command text={authorizeCommand("<lcn-id>", projectId)} /></li>
    </ol><p className="control-muted">{t("compute.add.note")}</p>
    <p className="control-muted">{t("compute.add.rotate")}</p><Command text="pados node rotate" /></details>;
}
