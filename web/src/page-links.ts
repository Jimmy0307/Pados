// SPDX-License-Identifier: AGPL-3.0-only
// Page links that work at the site root (the local dev server) and under a sub-path (a build with base "/Pados/").
// Pages are joined to Vite's BASE_URL; an absolute "/operator.html" would leave the sub-path.

import { hasMessage, type Translate } from "./i18n";
import { routeHash } from "./router";

export type ConsolePage = "remote" | "operator";
export type RemoteViewId = "map" | "tasks" | "jobs" | "projects" | "attention" | "actions";

const REMOTE_VIEW_IDS: readonly RemoteViewId[] = ["map", "tasks", "jobs", "projects", "attention", "actions"];

function normalizedBase(base: string): string {
  const trimmed = (base || "/").trim();
  if (trimmed === "./" || trimmed === ".") return "./";
  const withLead = trimmed.startsWith("/") ? trimmed : `/${trimmed}`;
  return withLead.endsWith("/") ? withLead : `${withLead}/`;
}

/** The page's URL under ``base``. The Remote console is the site's index page; the operator console is operator.html. */
export function pageHref(page: ConsolePage, base: string, query: Record<string, string> = {}): string {
  const params = new URLSearchParams(query).toString();
  const path = `${normalizedBase(base)}${page === "operator" ? "operator.html" : ""}`;
  return params ? `${path}?${params}` : path;
}

/** The Remote console view named by ``?view=`` (a deep link from the operator inbox), else the Work Map. */
export function remoteInitialView(search: string): RemoteViewId {
  const requested = new URLSearchParams(search).get("view");
  return REMOTE_VIEW_IDS.find((view) => view === requested) ?? "map";
}

export type InboxOpen = {
  surface: "REMOTE_CONSOLE" | "CONTROL_CENTER" | "API";
  view?: string;
  approval_id?: string;
  path?: string;
  needs?: string[];
};

export type InboxAction =
  | { kind: "link"; href: string; label: string; hint: string }
  | { kind: "in-console"; view: "approvals"; approvalId: string; label: string; hint: string }
  | { kind: "reference"; path: string; hint: string };

function needsHint(needs: string[] | undefined, t: Translate): string {
  const parts = (needs ?? []).map((need) => {
    const key = `open.needs.${need}`;
    return hasMessage(key) ? t(key) : need;
  });
  return parts.length ? t("open.needs", { needs: parts.join(t("open.needs.separator")) }) : "";
}

/** Where a person acts on an inbox item. A result is decided on the decisions page, with the person's key. */
export function inboxAction(open: InboxOpen | undefined, target: string, base: string, t: Translate): InboxAction {
  if (open?.surface === "REMOTE_CONSOLE") {
    return { kind: "link", href: pageHref("remote", base, { view: open.view || "actions" }),
      label: t("open.remote"), hint: needsHint(open.needs, t) };
  }
  if (open?.surface === "CONTROL_CENTER" && open.view === "decisions") {
    return { kind: "link", href: routeHash({ page: "decisions" }), label: t("open.decide"), hint: needsHint(open.needs, t) };
  }
  if (open?.surface === "CONTROL_CENTER" && open.approval_id) {
    return { kind: "in-console", view: "approvals", approvalId: open.approval_id, label: t("review.open"),
      hint: needsHint(open.needs, t) };
  }
  return { kind: "reference", path: open?.path || target,
    hint: t("open.reference") };
}
