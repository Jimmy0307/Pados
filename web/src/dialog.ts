// SPDX-License-Identifier: AGPL-3.0-only
// Keyboard use of a dialog: focus goes in when it opens, stays inside while it is open, Escape closes it, and focus goes
// back to where it came from. Put the returned ref on the element with role="dialog" aria-modal="true" tabIndex={-1}.
import { useEffect, useRef, type RefObject } from "react";

const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), summary, [tabindex]:not([tabindex="-1"])';

function focusable(root: HTMLElement): HTMLElement[] {
  return [...root.querySelectorAll<HTMLElement>(FOCUSABLE)].filter((element) => element.getClientRects().length > 0);
}

/** Where Tab goes next inside ``items`` when it would leave them, or ``null`` when the browser's own step stays inside. */
export function wrapFocus<T>(items: readonly T[], active: T | null, backwards: boolean): T | null {
  if (items.length === 0) return null;
  const at = active === null ? -1 : items.indexOf(active);
  if (backwards) return at <= 0 ? items[items.length - 1] : null;
  return at === -1 || at === items.length - 1 ? items[0] : null;
}

/** ``trap: false``: a panel beside the page, where Tab may leave it. */
export function useDialog<T extends HTMLElement>(onClose: () => void, trap: boolean = true): RefObject<T | null> {
  const box = useRef<T>(null);
  const close = useRef(onClose);
  useEffect(() => { close.current = onClose; });
  useEffect(() => {
    const element = box.current;
    if (!element) return undefined;
    const before = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    (focusable(element)[0] ?? element).focus();
    const pressed = (event: KeyboardEvent): void => {
      if (event.key === "Escape") { event.stopPropagation(); close.current(); return; }
      if (event.key !== "Tab" || !trap) return;
      const items = focusable(element);
      const active = document.activeElement instanceof HTMLElement ? document.activeElement : null;
      const next = items.length === 0 ? element : wrapFocus(items, active, event.shiftKey);
      if (next) { event.preventDefault(); next.focus(); }
    };
    document.addEventListener("keydown", pressed, true);
    return () => { document.removeEventListener("keydown", pressed, true); if (before?.isConnected) before.focus(); };
  }, [trap]);
  return box;
}
