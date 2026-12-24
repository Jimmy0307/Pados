// SPDX-License-Identifier: AGPL-3.0-only
// The pages of the Control Center and their groups: the one place where a page is added to the navigation.
// To add a page: add its id to ``ALL_PAGES``, a row to its group here, and its element to ``pages`` in control-content.tsx.
import type { MessageKey } from "./i18n";

export const ALL_PAGES = [
  "today", "board", "timeline", "search", "goals", "chat", "workmap", "decisions", "monitor", "factory", "recovery", "schedules", "research",
  "product", "workloop", "work", "approvals", "inbox",
  "knowledge", "memory", "obsidian", "providers", "models", "devices", "usage",
  "mission", "operations", "resources", "dashboard", "runs", "projects", "database", "system",
  "settings", "integrations", "extensions", "identity", "corpus",
] as const;
export type Page = (typeof ALL_PAGES)[number];
/** The page an installation opens on. Change it here only. */
export const HOME_PAGE: Page = "goals";
export type NavItem = { id: Page; label: MessageKey };
/** ``folded``: opened by the person, or because the page that is open is in it. */
export type NavGroup = { id: string; label: MessageKey; pages: readonly NavItem[]; folded?: boolean };

// Grouped by what a person does. The folded group holds the read-only and single-step views whose function is also part
// of a page above, and the technical tables: nothing was removed, and every one of them keeps its address.
export const NAV_GROUPS: readonly NavGroup[] = [
  { id: "plan", label: "nav.group.plan", pages: [
    { id: "today", label: "nav.today" }, { id: "goals", label: "nav.goals" }, { id: "product", label: "nav.projects" }, { id: "board", label: "nav.board" },
    { id: "timeline", label: "nav.timeline" }, { id: "workmap", label: "nav.workmap" }, { id: "search", label: "nav.search" }] },
  { id: "work", label: "nav.group.work", pages: [
    { id: "decisions", label: "nav.decisions" }, { id: "workloop", label: "nav.work" }, { id: "monitor", label: "nav.monitor" }, { id: "factory", label: "nav.factory" }, { id: "schedules", label: "nav.schedules" }, { id: "recovery", label: "nav.recovery" }] },
  { id: "knowledge", label: "nav.group.knowledge", pages: [{ id: "chat", label: "nav.chat" }, { id: "knowledge", label: "nav.knowledge" }, { id: "research", label: "nav.research" }, { id: "memory", label: "nav.memory" }, { id: "obsidian", label: "nav.obsidian" }] },
  { id: "ai", label: "nav.group.ai", pages: [{ id: "providers", label: "nav.providers" }, { id: "models", label: "nav.models" }, { id: "devices", label: "nav.devices" }, { id: "usage", label: "nav.usage" }] },
  { id: "system", label: "nav.group.system", pages: [
    { id: "settings", label: "nav.settings" }, { id: "identity", label: "nav.identity" }, { id: "integrations", label: "nav.integrations" }, { id: "extensions", label: "nav.extensions" },
    { id: "operations", label: "nav.operations" }, { id: "resources", label: "nav.resources" }] },
  { id: "advanced", label: "nav.group.advanced", folded: true, pages: [
    { id: "mission", label: "nav.mission" }, { id: "dashboard", label: "nav.dashboard" }, { id: "runs", label: "nav.runs" }, { id: "system", label: "nav.system" },
    { id: "inbox", label: "nav.inbox" }, { id: "approvals", label: "nav.approvals" }, { id: "work", label: "nav.newWork" },
    { id: "projects", label: "nav.registered" }, { id: "database", label: "nav.database" }, { id: "corpus", label: "corpus.surface.operator" }] },
];

/** Pages whose calls need this browser's session or the control token (writes, and the /control read projections). */
export const CONTROL_PAGES: ReadonlySet<Page> = new Set<Page>(["goals", "schedules", "research", "chat", "models", "devices", "usage", "workmap", "decisions", "monitor", "factory", "recovery", "product", "workloop", "work",
  "approvals", "knowledge", "memory", "obsidian", "today", "board", "timeline", "search", "providers", "resources", "operations", "settings", "integrations", "extensions"]);

export function pageLabel(page: Page): MessageKey {
  return NAV_GROUPS.flatMap((group) => group.pages).find((item) => item.id === page)?.label ?? "nav.label";
}

export function groupOf(page: Page): string | null {
  return NAV_GROUPS.find((group) => group.pages.some((item) => item.id === page))?.id ?? null;
}
