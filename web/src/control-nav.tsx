// SPDX-License-Identifier: AGPL-3.0-only
// The Control Center's navigation: groups with a heading; the advanced group is folded until it is needed; on a phone a
// menu button that shows the current page.
import { useEffect, useRef, useState, type ReactElement } from "react";
import { useT } from "./i18n";
import { groupOf, NAV_GROUPS, pageLabel, type NavGroup, type Page } from "./navigation";

type ControlNavProps = { page: Page; onPage: (page: Page) => void };

export function ControlNav({ page, onPage }: ControlNavProps): ReactElement {
  const t = useT();
  const [open, setOpen] = useState(false);
  const menu = useRef<HTMLButtonElement>(null);
  const choose = (next: Page): void => { onPage(next); setOpen(false); };
  const close = (): void => { if (open) { setOpen(false); menu.current?.focus(); } };
  return <>
    <button ref={menu} type="button" className="control-button nav-menu" aria-expanded={open} aria-controls="control-nav" onClick={() => setOpen(!open)}>
      <span>{t("nav.menu")}</span><strong>{t(pageLabel(page))}</strong></button>
    <nav id="control-nav" className={open ? "nav-open" : ""} aria-label={t("nav.label")} onKeyDown={(event) => { if (event.key === "Escape") close(); }}>
      {NAV_GROUPS.map((group) => <Group key={group.id} group={group} page={page} onChoose={choose} />)}
    </nav>
  </>;
}

function Group({ group, page, onChoose }: { group: NavGroup; page: Page; onChoose: (page: Page) => void }): ReactElement {
  const t = useT();
  const here = groupOf(page) === group.id;
  const [open, setOpen] = useState(!group.folded || here);
  useEffect(() => { if (here) setOpen(true); }, [here]);
  return <div role="group" aria-labelledby={`nav-${group.id}`} className="nav-group">
    {group.folded
      ? <button type="button" id={`nav-${group.id}`} className="nav-heading nav-fold" aria-expanded={open} data-fold={group.id} onClick={() => setOpen(!open)}><span aria-hidden="true">{open ? "▾" : "▸"}</span> {t(group.label)}</button>
      : <p id={`nav-${group.id}`} className="nav-heading">{t(group.label)}</p>}
    {open && group.pages.map((item) => <button type="button" key={item.id} data-page={item.id} className={page === item.id ? "active" : ""} aria-current={page === item.id ? "page" : undefined}
      onClick={() => onChoose(item.id)}>{t(item.label)}</button>)}
  </div>;
}
