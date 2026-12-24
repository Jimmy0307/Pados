// SPDX-License-Identifier: AGPL-3.0-only
// The current page address as React state. The browser's own history is the only store: reload, back, forward and a copied
// link all come through here. Leaving a page with text that was not sent asks first, in both directions of the history.
import { useCallback, useEffect, useRef, useState } from "react";
import { HOME, leavesView, parseRoute, routeHash, type Route } from "./router";
import { watchUnsaved, type UnsavedWatcher } from "./unsaved";

/** A new history entry, or a change of the address of the entry that is open. ``force``: nothing on the page is lost. */
export type GoOptions = { replace?: boolean; force?: boolean };
export type Go = (route: Route, options?: GoOptions) => boolean;
export type RouteState = { route: Route; /** Counts the entries that were opened: a new one starts its page afresh. */ visit: number; go: Go };

/** What is replaced when only the selection changes. */
const SELECTED_FIELDS = '[data-testid="task-editor"], [data-testid="memory-detail"]';
type Entry = { index: number };

function entryIndex(state: unknown): number | null {
  const value = typeof state === "object" && state !== null && "padosIndex" in state ? state.padosIndex : null;
  return typeof value === "number" ? value : null;
}

function writeEntry(route: Route, index: number, replace: boolean): void {
  const state = { padosIndex: index };
  if (replace) window.history.replaceState(state, "", routeHash(route));
  else window.history.pushState(state, "", routeHash(route));
}

export function useRoute(first: Route | null, ask: () => boolean): RouteState {
  const [shown, setShown] = useState(() => ({ route: first ?? parseRoute(window.location.hash) ?? HOME, visit: 0 }));
  const current = useRef<Route>(shown.route);
  const entry = useRef<Entry>({ index: entryIndex(window.history.state) ?? 0 });
  const watcher = useRef<UnsavedWatcher | null>(null);
  const question = useRef(ask);
  useEffect(() => { question.current = ask; });

  const mayLeave = useCallback((to: Route): boolean => {
    const lost = watcher.current?.hasUnsaved(leavesView(current.current, to) ? undefined : SELECTED_FIELDS) ?? false;
    return !lost || question.current();
  }, []);

  const show = useCallback((route: Route, index: number, opened: boolean): void => {
    current.current = route;
    entry.current = { index };
    setShown((before) => ({ route, visit: before.visit + (opened ? 1 : 0) }));
  }, []);

  const go = useCallback<Go>((route, { replace = false, force = false } = {}) => {
    const same = routeHash(route) === routeHash(current.current);
    if (same && replace) return true;
    if (!force && !mayLeave(route)) return false;
    const index = entry.current.index + (replace || same ? 0 : 1);
    writeEntry(route, index, replace || same);
    show(route, index, !replace);
    return true;
  }, [mayLeave, show]);

  useEffect(() => {
    watcher.current = watchUnsaved(document);
    writeEntry(current.current, entry.current.index, true);  // an address that named no page now names the one shown
    const moved = (): void => {
      const route = parseRoute(window.location.hash) ?? HOME;
      const index = entryIndex(window.history.state) ?? entry.current.index + 1;
      if (routeHash(route) === routeHash(current.current) && index === entry.current.index) return;
      if (mayLeave(route)) { writeEntry(route, index, true); show(route, index, true); }
      else window.history.go(entry.current.index - index);  // back to the entry whose page is still open
    };
    const closing = (event: BeforeUnloadEvent): void => { if (watcher.current?.hasUnsaved()) event.preventDefault(); };
    window.addEventListener("popstate", moved);
    window.addEventListener("beforeunload", closing);
    return () => {
      watcher.current?.stop();
      window.removeEventListener("popstate", moved);
      window.removeEventListener("beforeunload", closing);
    };
  }, [mayLeave, show]);

  return { route: shown.route, visit: shown.visit, go };
}
