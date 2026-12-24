// SPDX-License-Identifier: AGPL-3.0-only
// The address of a page: ``#/<page>?project=…&goal=…``. A hash works the same at the site root and under /ui/, needs no
// server route and is never sent to a server. Only closed names and bounded ids are read from it; anything else is dropped.
// The one exception is ``q``: the words of a search the person ran. They are in the address because reload, back and a copied
// link can bring the results back only from there. They stay in this browser's history, like any address; words that are only
// typed are not written.
import { ALL_PAGES, HOME_PAGE, type Page } from "./navigation";

/** What a link can point to inside a page. A name that is not here is ignored. */
export const ROUTE_PARAMS = ["project", "goal", "task", "run", "request", "document", "approval", "draft", "conversation", "memory", "q"] as const;
export type RouteParam = (typeof ROUTE_PARAMS)[number];
export type Route = { readonly page: Page } & { readonly [name in RouteParam]?: string };
export const HOME: Route = { page: HOME_PAGE };

const ID = /^[\p{L}\p{N}][\p{L}\p{N}._:/ -]{0,199}$/u;

const MAX_WORDS = 500;
/** Old addresses of a page that became part of another one. */
const MOVED: ReadonlyMap<string, Page> = new Map<string, Page>([["work", "workloop"]]);
/** What is only selected on a page: changing it leaves the rest of the page as it is. */
const SELECTED = { task: undefined, memory: undefined } as const;

function isValue(name: RouteParam, value: string): boolean {
  // Words and file names may hold any sign; they are only ever shown as text or sent as a value.
  return name === "q" || name === "document" ? value.trim() !== "" && value.length <= MAX_WORDS && !/\p{C}/u.test(value) : ID.test(value);
}

function isPage(value: string): value is Page {
  return (ALL_PAGES as readonly string[]).includes(value);
}

/** The route in a location hash, or ``null`` when the hash is not a page address or names no known page. */
export function parseRoute(hash: string): Route | null {
  const found = /^#\/([a-z]+)(?:\?(.*))?$/s.exec(hash);
  const page = found && (MOVED.get(found[1]) ?? found[1]);
  if (!page || !isPage(page)) return null;
  const query = new URLSearchParams(found?.[2] ?? "");
  const params = ROUTE_PARAMS.flatMap((name) => {
    const value = query.get(name);
    return value && isValue(name, value) ? [[name, value] as const] : [];
  });
  return { page, ...Object.fromEntries(params) };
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

/** Whether going from one address to the other replaces what is on the page (a selected task or memory does not). */
export function leavesView(from: Route, to: Route): boolean {
  return routeHash({ ...from, ...SELECTED }) !== routeHash({ ...to, ...SELECTED });
}
