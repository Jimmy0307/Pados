// SPDX-License-Identifier: AGPL-3.0-only
// 設定 (Settings): a shell around the registered sections (settings-sections.tsx). Display choices belong to this browser;
// the settings of PADOS are read from the server, and only a few may be changed, with the control token.
import { useState, type ReactElement } from "react";
import { hasControlAuth, isOperatorAuth } from "./control-auth";
import { useT } from "./i18n";
import { useFormatDate } from "./i18n/page-locale";
import type { Page } from "./navigation";
import { useLoad } from "./product-load";
import { Loading, Section } from "./product-ui";
import { SETTINGS_SECTIONS, type SettingsContext } from "./settings-sections";
import { settingsView } from "./work-api";
import type { SettingsView } from "./work-types";
import { codeText, PageTitle, WorkFailed, type Access } from "./work-ui";

type SettingsPageProps = Access & { onPage: (page: Page) => void };

/** Moves to a section of this page. The address names the page, so it is not a link. */
function toSection(id: string): void {
  const section = document.getElementById(`settings-${id}`);
  section?.scrollIntoView({ block: "start" });
  section?.focus({ preventScroll: true });
}

export function SettingsPage({ auth, onSessionLost, onPage }: SettingsPageProps): ReactElement {
  const t = useT();
  const allowed = hasControlAuth(auth);
  const loaded = useLoad(allowed ? () => settingsView(auth) : null, [auth, allowed], onSessionLost);
  const [changed, setChanged] = useState<{ view: SettingsView; after: SettingsView | null } | null>(null);
  const view = changed && changed.after === loaded.data ? changed.view : loaded.data;
  const context: SettingsContext = { auth, view, onView: (next) => setChanged({ view: next, after: loaded.data }), onReload: loaded.reload, onSessionLost };
  return <>
    <PageTitle title="settings.title" detail="settings.detail" />
    <nav className="work-jump" aria-label={t("settings.sections")}>{SETTINGS_SECTIONS.map((section) => section.page
      ? <button key={section.id} type="button" className="control-button" onClick={() => onPage(section.page ?? "settings")}>{t(section.title)} →</button>
      : <button key={section.id} type="button" className="control-button" onClick={() => toSection(section.id)}>{t(section.title)}</button>)}</nav>
    {view?.restart_required && <p className="work-note" role="status" data-testid="restart-required">{t("settings.restart")}</p>}
    {!allowed && <p className="control-muted">{t("auth.required")}</p>}
    {allowed && !isOperatorAuth(auth) && <p className="control-muted">{t("settings.needsToken")}</p>}
    {loaded.loading && !view && <Loading />}
    {Boolean(loaded.error) && <WorkFailed error={loaded.error} onRetry={loaded.reload} />}
    {SETTINGS_SECTIONS.filter((section) => section.render && (section.id === "display" || view)).map((section) => <div key={section.id} id={`settings-${section.id}`} tabIndex={-1}>
      <Section title={t(section.title)} testId={`settings-${section.id}`}>{section.detail && <p className="control-muted">{t(section.detail)}</p>}{section.render?.(context)}</Section></div>)}
    {view && view.history.length > 0 && <Section title={t("settings.history")} testId="settings-history"><SettingsHistoryList view={view} /></Section>}
  </>;
}

function SettingsHistoryList({ view }: { view: SettingsView }): ReactElement {
  const t = useT();
  const date = useFormatDate();
  return <ul className="product-log">{view.history.map((entry) => <li key={entry.revision}>{codeText(t, "setting", entry.key)}: {entry.before ?? t("settings.none")} → {entry.after ?? t("settings.none")} <small className="control-muted">{date(entry.at)}</small></li>)}</ul>;
}
