// SPDX-License-Identifier: AGPL-3.0-only
// The top bar: the product's name (opens the first page), where this page runs, and the language switch.
import { useContext, type MouseEvent, type ReactElement } from "react";
import { LocaleContext, useT } from "./i18n";
import { LocaleSwitch, SetLocaleContext } from "./i18n/page-locale";

export function ShellTopbar({ onHome }: { onHome: () => void }): ReactElement {
  const t = useT();
  const locale = useContext(LocaleContext);
  const setLocale = useContext(SetLocaleContext);
  return <header className="shell-topbar">
    <button type="button" className="shell-brand" onClick={onHome} aria-label={`PADOS ${t("nav.brand")} · ${t("corpus.surface.control")}`}><strong>PADOS</strong><span>{t("nav.brand")}</span></button>
    <div className="runtime-actions"><LocaleSwitch locale={locale} onChange={setLocale} /><span className="runtime-pill"><span className="pulse" /> {t("corpus.localhostOnly")}</span></div>
  </header>;
}

/** The first thing Tab reaches: past the navigation. The address names a page, so this moves the focus itself. */
export function SkipLink({ target }: { target: string }): ReactElement {
  const t = useT();
  const skip = (event: MouseEvent): void => { event.preventDefault(); document.getElementById(target)?.focus(); };
  return <a className="skip-link" href={`#${target}`} onClick={skip}>{t("shell.skip")}</a>;
}
