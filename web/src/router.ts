// SPDX-License-Identifier: AGPL-3.0-only
// The address of a page: ``#/<page>?project=…&goal=…``. A hash works the same at the site root and under /ui/, needs no
// server route and is never sent to a server. Only closed names and bounded ids are read from it; anything else is dropped.
import { ALL_PAGES, HOME_PAGE, type Page } from "./navigation";

/** What a link can point to inside a page. A name that is not here is ignored. */
export const ROUTE_PARAMS = ["project", "goal", "task", "run", "request", "document", "approval", "draft"] as const;
export type RouteParam = (typeof ROUTE_PARAMS)[number];
export type Route = { readonly page: Page } & { readonly [name in RouteParam]?: string };
export const HOME: Route = { page: HOME_PAGE };

const ID = /^[\p{L}\p{N}][\p{L}\p{N}._:/ -]{0,199}$/u;

function isPage(value: string): value is Page {
  return (ALL_PAGES as readonly string[]).includes(value);
}

/** The route in a location hash, or ``null`` when the hash is not a page address or names no known page. */
export function parseRoute(hash: string): Route | null {
  const found = /^#\/([a-z]+)(?:\?(.*))?$/s.exec(hash);
  if (!found || !isPage(found[1])) return null;
  const query = new URLSearchParams(found[2] ?? "");
  const params = ROUTE_PARAMS.flatMap((name) => {
    const value = query.get(name);
    return value && ID.test(value) ? [[name, value] as const] : [];
  });
  return { page: found[1], ...Object.fromEntries(params) };
}

/** The hash of a route: parameters always in one order, so equal routes have equal addresses. */
export function routeHash(route: Route): string {
  const query = new URLSearchParams();
  for (const name of ROUTE_PARAMS) {
    const value = route[name];
    if (value) query.set(name, value);
  }
  const text = query.toString();
  return `#/${route.page}${text ? `?${text}` : ""}`;
}

/** Whether going from one address to the other replaces what is on the page (a selected task does not). */
export function leavesView(from: Route, to: Route): boolean {
  return routeHash({ ...from, task: undefined }) !== routeHash({ ...to, task: undefined });
}
