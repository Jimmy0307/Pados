// SPDX-License-Identifier: AGPL-3.0-only
import { useCallback, useEffect, useMemo, useState, type FormEvent, type ReactElement } from "react";
import { createRoot } from "react-dom/client";
import { RemoteApiError, RemoteClient, describeRemoteFailure, deriveBanner, homeBaseUnreachable, unseen, type AttentionProjection, type ConnectivityProjection, type RemoteNodes, type RemoteNotification, type RemoteRun, type StepUpBinding, type WorkMapProjection } from "./remote-api";
import { LocaleContext, hasMessage, useT, type Locale, type MessageKey, type Translate } from "./i18n";
import { message, say, type Message } from "./i18n/message";
import { LocaleSwitch, usePageLocale } from "./i18n/page-locale";
import { ActionsSignInHint, ActionsView, AttentionView, ConnectivityBanner, JobsView, LocalConsoleHint, ProjectsView, REMOTE_VIEWS, TaskAssignmentView, WorkMapView, type RemoteView } from "./remote-console";
import { remoteInitialView } from "./page-links";
import "./remote.css";
import "./theme.css";

/** The text a person confirms before the authenticator is asked: the exact candidate the server presented. */
function decisionText(binding: StepUpBinding, t: Translate): string {
  const verb = `remote.confirm.${binding.action}`;
  const kind = t(binding.kind === "RESULT_CANDIDATE" ? "remote.confirm.result" : "remote.confirm.run");
  return [
    t(hasMessage(verb) ? verb : "remote.confirm.other", { action: binding.action, kind, id: binding.candidate_id }),
    t("remote.confirm.digest", { digest: binding.candidate_digest.slice(0, 16), project: binding.project_id }),
    t("remote.confirm.scope", { classification: binding.classification, version: String(binding.expected_scope_version) }),
    "",
    t("remote.confirm.verify"),
  ].join("\n");
}

/** Only the time of the newest notification already looked at is kept in the browser: no id, project or title. */
const SEEN_KEY = "pados.remote.notifications.seen";
function readSeen(): string {
  try { return window.localStorage.getItem(SEEN_KEY) ?? ""; } catch { return ""; }
}
function rememberSeen(items: RemoteNotification[], seen: string): string {
  const newest = items.reduce((latest, item) => (item.created_at > latest ? item.created_at : latest), seen);
  try { window.localStorage.setItem(SEEN_KEY, newest); } catch { /* storage is off: the mark lasts until the page closes */ }
  return newest;
}

function RemoteApp({ locale, onLocale }: { locale: Locale; onLocale: (locale: Locale) => void }): ReactElement {
  const t = useT();
  // Sign-in values live in memory only and are not written to browser storage.
  const [client, setClient] = useState<RemoteClient | null>(null);
  const [endpoint, setEndpoint] = useState("");
  const [endpointConfirmed, setEndpointConfirmed] = useState(false);
  // ?view=actions (the operator inbox's link for a result waiting for acceptance) opens that view after sign-in.
  const [view, setView] = useState<RemoteView>(() => remoteInitialView(window.location.search));
  const [attention, setAttention] = useState<AttentionProjection | null>(null);
  const [workMap, setWorkMap] = useState<WorkMapProjection | null>(null);
  const [nodes, setNodes] = useState<RemoteNodes | undefined>();
  const [notifications, setNotifications] = useState<RemoteNotification[]>([]);
  const [seen, setSeen] = useState(readSeen);
  const [notice, setNotice] = useState<Message | null>(null);
  const [selectedNode, setSelectedNode] = useState<string | null>(null);
  const [reachable, setReachable] = useState(true);
  const [browserOnline, setBrowserOnline] = useState(typeof navigator === "undefined" ? true : navigator.onLine);
  const [connectivity, setConnectivity] = useState<ConnectivityProjection | null>(null);
  const [lastSync, setLastSync] = useState<Date | undefined>();

  // Reconnect = authenticate + fetch current authoritative projections.
  // Browser history is never used to reconstruct job state.
  const refresh = useCallback(async () => {
    if (!client) return;
    try {
      const [nextAttention, nextWorkMap, nextNodes] = await Promise.all([
        client.attention(), client.workMap(), client.nodes(),
      ]);
      setAttention(nextAttention);
      setWorkMap(nextWorkMap);
      setNodes(nextNodes);
      // Optional projection: an older or unconfigured Home Base simply has none.
      setConnectivity(await client.connectivity().catch(() => null));
      setNotifications(await client.notifications().catch(() => []));
      setReachable(true);
      setNotice(null);
      setLastSync(new Date());
    } catch (error) {
      if (homeBaseUnreachable(error)) {
        setReachable(false);  // OFFLINE / RECONNECTING, never an answer from the Home Base
      } else {
        setReachable(true);
        setNotice(message((translate) => describeRemoteFailure(error, translate)));
      }
    }
  }, [client]);

  useEffect(() => { void refresh(); }, [refresh]);
  useEffect(() => {
    const online = () => { setBrowserOnline(true); void refresh(); };
    const offline = () => setBrowserOnline(false);
    window.addEventListener("online", online);
    window.addEventListener("offline", offline);
    return () => { window.removeEventListener("online", online); window.removeEventListener("offline", offline); };
  }, [refresh]);
  useEffect(() => {
    if (!client) return;
    // Connected: look for news once a minute while the page is visible, and leave the messages on the page alone.
    // Disconnected: try to get back sooner.
    const news = () => { if (!document.hidden) void client.notifications().then(setNotifications).catch(() => undefined); };
    const timer = window.setInterval(() => (reachable ? news() : void refresh()), reachable ? 60_000 : 5000);
    return () => window.clearInterval(timer);
  }, [client, reachable, refresh]);

  const fresh = useMemo(() => new Set(unseen(notifications, seen).map((item) => item.notification_id)), [notifications, seen]);
  function openView(next: RemoteView): void {
    if (view === "attention" && next !== "attention") setSeen(rememberSeen(notifications, seen));
    setView(next);
  }

  function signIn(event: FormEvent<HTMLFormElement>): void {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const remoteEndpoint = String(data.get("endpoint") || "");
    if (!endpointConfirmed) {
      setNotice(say("remote.notice.confirmOrigin"));
      return;
    }
    try {
      const next = new RemoteClient(
        { actor: String(data.get("actor") || ""), proof: String(data.get("proof") || "") },
        undefined,
        remoteEndpoint,
      );
      setEndpoint(remoteEndpoint);
      setClient(next);
      setNotice(null);
    } catch {
      setNotice(say("remote.notice.endpointInvalid"));
    }
  }

  async function act(label: MessageKey, run: () => Promise<{ outcome: string }>): Promise<{ outcome: string } | null> {
    try {
      const result = await run();
      // Refresh first: a successful refresh clears notices, and the outcome must stay visible.
      await refresh();
      setNotice(message((translate) => translate("remote.notice.outcome", { action: translate(label), outcome: result.outcome })));
      return result;
    } catch (error) {
      setNotice(message((translate) => translate("remote.notice.outcome", { action: translate(label), outcome: describeRemoteFailure(error, translate) })));
      return null;
    }
  }

  async function createTask(project: string, intent: string, priority: "LOW" | "NORMAL" | "HIGH", deadline?: string): Promise<boolean> {
    if (!client) return false;
    return (await act("remote.act.createTask", () => client.startTask(project, intent, priority, deadline))) !== null;
  }

  if (!client) {
    return <main className="rc-shell rc-signin-shell"><p className="rc-eyebrow">{t("remote.eyebrow")}</p><h1>PADOS</h1>
      <LocaleSwitch locale={locale} onChange={onLocale} />
      <p className="rc-intro">{t("remote.intro")}</p>
      <form className="rc-signin" onSubmit={signIn} aria-label={t("remote.signIn")}>
        <label>{t("remote.endpoint")} <span className="rc-optional">{t("remote.endpoint.blank")}</span><input name="endpoint" type="url" placeholder="https://pados.example.com" value={endpoint} onChange={(event) => { setEndpoint(event.target.value); setEndpointConfirmed(false); }} /></label>
        <label className="rc-origin-confirm"><input aria-label={t("remote.endpoint.confirm")} type="checkbox" checked={endpointConfirmed} onChange={(event) => setEndpointConfirmed(event.target.checked)} />
          {t("remote.endpoint.trust", { origin: endpoint || window.location.origin })}</label>
        <label>{t("remote.actor")}<input name="actor" autoComplete="username" required /></label>
        <label>{t("remote.proof")}<input name="proof" type="password" autoComplete="current-password" required /></label>
        <button type="submit">{t("remote.connect")}</button>
      </form>
      {notice && <p className="rc-notice" role="alert">{notice.render(t)}</p>}
      <p className="rc-note">{t("remote.memoryOnly")}</p>
      {view === "actions" && <ActionsSignInHint />}
      <LocalConsoleHint />
    </main>;
  }

  // Every decision runs a fresh WebAuthn step-up bound to the exact candidate the server presents.
  const onDecide = (run: RemoteRun, decision: "approve" | "reject") => void act(decision === "approve" ? "remote.act.approve" : "remote.act.reject", () => client.decide(
    run, decision, undefined, (binding) => window.confirm(decisionText(binding, t))));
  const onControl = (run: RemoteRun, action: "pause" | "cancel"): void => {
    if (window.confirm(t(action === "pause" ? "remote.jobs.pause.ask" : "remote.jobs.cancel.ask", { goal: run.goal || run.run_id }))) {
      void act(action === "pause" ? "remote.jobs.pause" : "remote.jobs.cancel", () => client.control(run, action));
    }
  };
  const onEnroll = () => void (async () => {
    try {
      const descriptor = await client.presenceDescriptor("pados-remote-device");
      setNotice(say("remote.notice.descriptor", { descriptor: JSON.stringify(descriptor) }));
    } catch (error) {
      setNotice(message((translate) => translate("remote.notice.outcome", { action: translate("remote.act.register"),
        outcome: error instanceof RemoteApiError ? describeRemoteFailure(error, translate) : translate("remote.notice.webauthnUnavailable") })));
    }
  })();

  return <main className="rc-shell rc-product-shell">
    <header className="rc-header"><div><p className="rc-eyebrow">{t("remote.eyebrow")}</p><h1>PADOS</h1></div>
      <div className="rc-header-actions"><span className="rc-endpoint-label">{endpoint || t("remote.thisHost")}</span><LocaleSwitch locale={locale} onChange={onLocale} /><button type="button" onClick={() => void refresh()}>{t("remote.refresh")}</button></div></header>
    <ConnectivityBanner banner={deriveBanner({ browserOnline, reachable, connectivity }, t)} lastSync={lastSync?.toLocaleTimeString(locale)} />
    {notice && <p className="rc-notice" role="status">{notice.render(t)}</p>}
    {!reachable && <p className="rc-offline-message" role="alert">{t("remote.offline")}</p>}
    {attention && workMap && <>
      {view === "map" && <WorkMapView projection={workMap} selectedId={selectedNode} onSelect={setSelectedNode} nodes={nodes} />}
      {view === "tasks" && <TaskAssignmentView tasks={workMap.tasks} projects={workMap.projects} onCreate={createTask} />}
      {view === "jobs" && <JobsView view={attention} onControl={onControl} />}
      {view === "projects" && <ProjectsView view={attention} />}
      {view === "attention" && <AttentionView view={attention} notifications={notifications} fresh={fresh} />}
      {view === "actions" && <ActionsView view={attention} onDecide={onDecide} onEnroll={onEnroll} />}
    </>}
    <nav className="rc-tabs" aria-label={t("remote.views")}>{REMOTE_VIEWS.map((item) =>
      <button key={item.id} type="button" aria-current={view === item.id ? "page" : undefined} onClick={() => openView(item.id)}>{t(item.label)}{item.id === "attention" && fresh.size > 0 &&
        <span className="rc-count" aria-label={t("remote.notifications.count", { count: fresh.size })}>{fresh.size}</span>}</button>)}</nav>
  </main>;
}

function Root(): ReactElement {
  const [locale, setLocale] = usePageLocale();
  return <LocaleContext.Provider value={locale}><RemoteApp locale={locale} onLocale={setLocale} /></LocaleContext.Provider>;
}

if ("serviceWorker" in navigator && window.isSecureContext) {
  void navigator.serviceWorker.register(`${import.meta.env.BASE_URL}remote-sw.js`).catch(() => undefined);
}
createRoot(document.getElementById("root") as HTMLElement).render(<Root />);
