// SPDX-License-Identifier: AGPL-3.0-only
// The pages of the Control Center and their groups: the one place where a page is added to the navigation.
// To add a page: add its id to ``Page``, a row to its group here, and its element to ``content`` in control-center.tsx.
import type { MessageKey } from "./i18n";

export type Page =
  | "today" | "board" | "timeline" | "search" | "goals" | "chat" | "workmap" | "decisions" | "monitor" | "recovery"
  | "product" | "workloop" | "work" | "approvals" | "inbox"
  | "knowledge" | "memory" | "obsidian" | "providers" | "models" | "usage"
  | "mission" | "operations" | "resources" | "dashboard" | "runs" | "projects" | "database" | "system"
  | "settings" | "integrations" | "identity";
export type NavItem = { id: Page; label: MessageKey };
export type NavGroup = { id: string; label: MessageKey; pages: readonly NavItem[] };

export const NAV_GROUPS: readonly NavGroup[] = [
  { id: "work", label: "nav.group.work", pages: [
    { id: "today", label: "nav.today" }, { id: "board", label: "nav.board" }, { id: "timeline", label: "nav.timeline" }, { id: "search", label: "nav.search" },
    { id: "goals", label: "nav.goals" }, { id: "chat", label: "nav.chat" }, { id: "workmap", label: "nav.workmap" }, { id: "decisions", label: "nav.decisions" },
    { id: "monitor", label: "nav.monitor" }, { id: "recovery", label: "nav.recovery" }] },
  { id: "projects", label: "nav.group.projects", pages: [
    { id: "product", label: "nav.projects" }, { id: "workloop", label: "nav.work" }, { id: "work", label: "nav.newWork" },
    { id: "approvals", label: "nav.approvals" }, { id: "inbox", label: "nav.inbox" }] },
  { id: "knowledge", label: "nav.group.knowledge", pages: [{ id: "knowledge", label: "nav.knowledge" }, { id: "memory", label: "nav.memory" }, { id: "obsidian", label: "nav.obsidian" }] },
  { id: "ai", label: "nav.group.ai", pages: [{ id: "providers", label: "nav.providers" }, { id: "models", label: "nav.models" }, { id: "usage", label: "nav.usage" }] },
  { id: "operations", label: "nav.group.operations", pages: [
    { id: "mission", label: "nav.mission" }, { id: "resources", label: "nav.resources" }, { id: "operations", label: "nav.operations" }, { id: "dashboard", label: "nav.dashboard" },
    { id: "runs", label: "nav.runs" }, { id: "projects", label: "nav.registered" }, { id: "database", label: "nav.database" }, { id: "system", label: "nav.system" }] },
  { id: "settings", label: "nav.group.settings", pages: [{ id: "settings", label: "nav.settings" }, { id: "integrations", label: "nav.integrations" }, { id: "identity", label: "nav.identity" }] },
];

/** Pages whose calls need this browser's session or the control token (writes, and the /control read projections). */
export const CONTROL_PAGES: ReadonlySet<Page> = new Set<Page>(["goals", "chat", "models", "usage", "workmap", "decisions", "monitor", "recovery", "product", "workloop", "work",
  "approvals", "knowledge", "memory", "obsidian", "providers", "resources", "operations", "settings", "integrations", "today", "board", "timeline", "search"]);

export function pageLabel(page: Page): MessageKey {
  return NAV_GROUPS.flatMap((group) => group.pages).find((item) => item.id === page)?.label ?? "nav.label";
}
