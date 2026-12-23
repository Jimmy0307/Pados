// SPDX-License-Identifier: AGPL-3.0-only
// The Control Center's navigation: groups with a heading; on a phone a menu button that shows the current page.
import { useState, type ReactElement } from "react";
import { useT } from "./i18n";
import { NAV_GROUPS, pageLabel, type Page } from "./navigation";

type ControlNavProps = { page: Page; onPage: (page: Page) => void };

export function ControlNav({ page, onPage }: ControlNavProps): ReactElement {
  const t = useT();
  const [open, setOpen] = useState(false);
  const choose = (next: Page): void => { onPage(next); setOpen(false); };
  return <>
    <button type="button" className="control-button nav-menu" aria-expanded={open} aria-controls="control-nav" onClick={() => setOpen(!open)}>
      <span>{t("nav.menu")}</span><strong>{t(pageLabel(page))}</strong></button>
    <nav id="control-nav" className={open ? "nav-open" : ""} aria-label={t("nav.label")}>
      {NAV_GROUPS.map((group) => <div key={group.id} role="group" aria-labelledby={`nav-${group.id}`} className="nav-group">
        <p id={`nav-${group.id}`} className="nav-heading">{t(group.label)}</p>
        {group.pages.map((item) => <button type="button" key={item.id} className={page === item.id ? "active" : ""} aria-current={page === item.id ? "page" : undefined}
          onClick={() => choose(item.id)}>{t(item.label)}</button>)}
      </div>)}
    </nav>
  </>;
}
