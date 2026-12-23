// SPDX-License-Identifier: AGPL-3.0-only
// The Control Center's single sign-on section (sso.ts): the providers to sign in with, the message for a return
// from a provider, and, once signed in, who the actor is and its roles per project. Hidden when the server offers
// no provider and no actor session. The actor's CSRF token lives in this hook's state (page memory) only.
import { useCallback, useEffect, useRef, useState, type ReactElement } from "react";
import { useT } from "./i18n";
import { message, say, type Message } from "./i18n/message";
import { RichText, useFormatDate } from "./i18n/page-locale";
import {
  ROLE_LABELS,
  consumeSsoReturn,
  loadSsoView,
  logoutActor,
  ssoFailure,
  ssoReturnMessage,
  type SsoReturn,
  type SsoView,
} from "./sso";

export type Sso = {
  view: SsoView;
  /** The provider's redirect back, read once on load (the address bar is already clean). */
  returned: SsoReturn | null;
  notice: Message | null;
  logout: () => Promise<void>;
};

// The provider's redirect back is read exactly once per page load (React may run state initialisers twice, and the
// operator console checks it before this section mounts), then the address bar is cleaned.
let pageReturn: { value: SsoReturn | null } | null = null;

export function pageSsoReturn(): SsoReturn | null {
  if (!pageReturn) pageReturn = { value: consumeSsoReturn() };
  return pageReturn.value;
}

export function useSso(): Sso {
  const [returned] = useState<SsoReturn | null>(pageSsoReturn);
  const [view, setView] = useState<SsoView>({ phase: "loading" });
  const [notice, setNotice] = useState<Message | null>(null);
  const mounted = useRef(true);
  const sequence = useRef(0);

  const refresh = useCallback(async () => {
    const ticket = ++sequence.current;  // a late answer to an earlier read is dropped
    const next = await loadSsoView();
    if (mounted.current && ticket === sequence.current) setView(next);
  }, []);

  useEffect(() => {
    mounted.current = true;
    void refresh();
    return () => { mounted.current = false; };
  }, [refresh]);

  const logout = useCallback(async () => {
    if (view.phase !== "signed-in") return;
    try {
      await logoutActor(view.profile);
      setNotice(say("sso.loggedOut"));
    } catch (error) {
      setNotice(message((t) => t("sso.logoutFailed", { reason: ssoFailure(error, t) })));
    }
    await refresh();
  }, [view, refresh]);

  return { view, returned, notice, logout };
}

/** Whether the page was opened by a provider's redirect back (the operator console then opens this section). */
export function openedBySsoReturn(): boolean {
  return pageSsoReturn() !== null;
}

function ReturnNotice({ returned }: { returned: SsoReturn }): ReactElement {
  const t = useT();
  if (returned.kind === "ok") return <p className="control-status control-status-ok" role="status">{ssoReturnMessage(returned, t)}</p>;
  return <div className="control-error" role="alert">
    <p>{ssoReturnMessage(returned, t)}</p>
    <details><summary>{t("sso.details")}</summary><p><RichText text={t("sso.errorCode")} parts={{ code: <code>{returned.code}</code> }} /></p></details>
  </div>;
}

function Roles({ projects }: { projects: { projectId: string; roles: string[] }[] }): ReactElement {
  const t = useT();
  if (!projects.length) return <p className="control-muted">{t("sso.roles.none")}</p>;
  return <div className="control-table-wrap" tabIndex={0}><table className="control-table" aria-label={t("sso.roles.table")}>
    <thead><tr><th>{t("sso.roles.project")}</th><th>{t("sso.roles.roles")}</th></tr></thead>
    <tbody>{projects.map((project) => <tr key={project.projectId}>
      <td><code>{project.projectId}</code></td>
      <td>{project.roles.map((role) => (ROLE_LABELS[role] ? t(ROLE_LABELS[role]) : role)).join(t("sso.roles.separator")) || "—"}</td>
    </tr>)}</tbody>
  </table></div>;
}

type SectionProps = { view: SsoView; returned: SsoReturn | null; notice?: Message | null; busy?: boolean; onLogout?: () => void };

/** The section itself: pure, so it renders the same in tests and in the page. */
export function SsoSection({ view, returned, notice = null, busy = false, onLogout }: SectionProps): ReactElement | null {
  const t = useT();
  const formatDate = useFormatDate();
  const returnNotice = returned ? <ReturnNotice returned={returned} /> : null;
  const noticeLine = notice ? <p role="status">{notice.render(t)}</p> : null;
  if (view.phase === "loading" || view.phase === "hidden") {
    // Nothing to offer; a return message (for example a refused sign-in) is still shown.
    return returnNotice || noticeLine ? <section className="control-card" aria-label={t("sso.section")}>{returnNotice}{noticeLine}</section> : null;
  }
  if (view.phase === "unavailable") {
    return <section className="control-card" aria-label={t("sso.section")}><h2>{t("sso.title")}</h2>{returnNotice}
      <p className="control-muted">{view.reason.render(t)}</p>{noticeLine}</section>;
  }
  const providers = view.providers.length
    ? <ul className="control-providers">{view.providers.map((provider) => <li key={provider.id}>
      <a className="control-button" href={provider.startUrl}>{t("sso.signIn", { provider: provider.label })}</a></li>)}</ul>
    : null;
  if (view.phase === "signed-out") {
    return <section className="control-card" aria-label={t("sso.section")}><h2>{t("sso.title")}</h2>{returnNotice}
      <p className="control-muted">{t("sso.signedOut.help")}</p>
      {providers}{noticeLine}</section>;
  }
  const { profile } = view;
  return <section className="control-card" aria-label={t("sso.section")}><h2>{t("sso.title")}</h2>{returnNotice}
    <div className="control-row"><p className="control-identity-status" role="status">
      <RichText text={t("sso.signedInAs")} parts={{ name: <strong>{profile.displayName}</strong>, actor: profile.actorId }} /></p>
      <button className="control-button" type="button" disabled={busy} onClick={onLogout}>{t("sso.logout")}</button></div>
    <dl className="control-facts">
      <dt>{t("sso.provider")}</dt><dd>{profile.providerId || "—"}</dd>
      <dt>{t("sso.issuer")}</dt><dd><code>{profile.issuerHost}</code></dd>
      <dt>{t("sso.expires")}</dt><dd>{formatDate(profile.expiresAt)}</dd>
    </dl>
    <Roles projects={profile.projects} />
    <p className="control-muted">{t("sso.signedIn.help")}</p>
    {noticeLine}</section>;
}

/** The section wired to the server: read on load, signed-in view from GET /identity/v1/me, actor-only logout. */
export function SsoPanel(): ReactElement | null {
  const sso = useSso();
  const [busy, setBusy] = useState(false);
  async function logout(): Promise<void> {
    setBusy(true);
    await sso.logout();
    setBusy(false);
  }
  return <SsoSection view={sso.view} returned={sso.returned} notice={sso.notice} busy={busy} onLogout={() => void logout()} />;
}
