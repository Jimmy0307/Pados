// SPDX-License-Identifier: AGPL-3.0-only
// The Control Center: the frame (top bar, navigation, access panel) around the page that the address names (router.ts).
import { useEffect, useMemo, useRef, useState, type ReactElement, type RefObject } from "react";
import { ReadAuthContext } from "./authorized-json";
import { PageContent, type PageProps, type WorkDraft } from "./control-content";
import { hasControlAuth, type ControlAuth } from "./control-auth";
import { ControlNav } from "./control-nav";
import { ShellTopbar, SkipLink } from "./control-topbar";
import { ControlAccessPanel, IdentityStatus, useIdentity, type Identity } from "./identity-panel";
import { ErrorGuard, PageFailed } from "./error-guard";
import { FirstSteps } from "./first-steps-panel";
import { useT } from "./i18n";
import { CONTROL_PAGES, HOME_PAGE, pageLabel, type Page } from "./navigation";
import { routeHash, type Route } from "./router";
import { openedBySsoReturn } from "./sso-panel";
import { useRoute, type RouteState } from "./use-route";

const MAIN_ID = "main";
/** Where a new person starts: the page an installation opens on, and the projects. */
const FIRST_STEPS_PAGES: ReadonlySet<Page> = new Set<Page>([HOME_PAGE, "product"]);
/** Pages about one project: the navigation opens them on the project that was open last. */
const PROJECT_PAGES: ReadonlySet<Page> = new Set<Page>(["goals", "chat", "knowledge", "workmap", "workloop", "board", "timeline", "memory", "obsidian"]);

/** The control token is held in memory only (never in browser storage) and only sent to /control; a session replaces it. */
function useControlAuth(identity: Identity): { auth: ControlAuth; controlValue: string; setControlValue: (value: string) => void } {
  const [controlValue, setControlValue] = useState("");
  const session = identity.view.phase === "paired" ? identity.view.session : null;
  const paired = session !== null;
  useEffect(() => { if (paired) setControlValue(""); }, [paired]);
  // Keyed on the values, not the view object: a fresh read of the same session must not refetch every panel.
  const csrfToken = session?.csrfToken ?? "";
  const deviceId = session?.deviceId ?? "";
  const auth = useMemo<ControlAuth>(() => csrfToken ? { kind: "session", csrfToken, deviceId } : controlValue, [csrfToken, deviceId, controlValue]);
  return { auth, controlValue, setControlValue };
}

/** After a page change the title names the page, and focus goes to its start so that a keyboard or screen reader is there. */
function usePageArrival(main: RefObject<HTMLElement | null>, { route, visit }: RouteState): void {
  const t = useT();
  const label = t(pageLabel(route.page));
  const shown = useRef({ page: route.page, visit });
  useEffect(() => { document.title = `${label} · PADOS`; }, [label]);
  useEffect(() => {
    const before = shown.current;
    shown.current = { page: route.page, visit };
    if (before.visit === visit) return;
    if (before.page !== route.page) window.scrollTo(0, 0);
    if (before.page !== route.page || document.activeElement === document.body) main.current?.focus({ preventScroll: true });
  }, [main, route.page, visit]);
}

/** The project that was open last, for this visit of the page only. */
function useLastProject(route: Route): string | undefined {
  const last = useRef<string | undefined>(route.project);
  useEffect(() => { if (route.project) last.current = route.project; }, [route.project]);
  return route.project ?? last.current;
}

function usePageProps(state: RouteState, access: PageProps["access"]): PageProps {
  const { route, visit, go } = state;
  // Words for the next work request belong to the one entry they were written for.
  const [draft, setDraft] = useState<{ visit: number; words: WorkDraft } | null>(null);
  const openWork: PageProps["openWork"] = (project, run, words) => {
    if (go({ page: "workloop", project, run })) setDraft(words ? { visit: visit + 1, words } : null);
  };
  return { access, route, visit, go, openWork, draft: draft?.visit === visit ? draft.words : null,
    openRequest: (project, request) => { go({ page: "workloop", project, request }); },
    openGoal: (project, goal, task) => { go({ page: "goals", project, goal, task }); },
    review: (approval) => { go({ page: "approvals", approval }); } };
}

export function ControlCenter(): ReactElement {
  const t = useT();
  const main = useRef<HTMLElement>(null);
  const [first] = useState<Route | null>(() => (openedBySsoReturn() ? { page: "identity" } : null));
  const state = useRoute(first, () => window.confirm(t("shell.unsaved")));
  const identity = useIdentity();
  const { auth, controlValue, setControlValue } = useControlAuth(identity);
  const page = usePageProps(state, { auth, pairingOffered: identity.view.phase === "unpaired", onSessionLost: identity.sessionLost });
  const lastProject = useLastProject(state.route);
  usePageArrival(main, state);
  const open = (next: Page): boolean => state.go({ page: next, project: PROJECT_PAGES.has(next) ? lastProject : undefined });
  const current = state.route.page;
  // Every other page only reads, but its reads need the same session or token, so offer pairing there until one exists.
  const offerAccess = CONTROL_PAGES.has(current) || (current !== "identity" && !hasControlAuth(auth));
  const reads = useMemo(() => ({ auth, onSessionLost: identity.sessionLost }), [auth, identity.sessionLost]);
  return <div className="app-shell">
    <SkipLink target={MAIN_ID} />
    <ShellTopbar onHome={() => open(HOME_PAGE)} />
    <div className="control-shell">
      <aside className="control-sidebar"><ControlNav page={current} onPage={open} />
        <div className="control-identity-side"><IdentityStatus view={identity.view} /></div><p className="control-muted control-side-note">{t("nav.note")}</p></aside>
      <main id={MAIN_ID} ref={main} tabIndex={-1} className="control-main" aria-label={t(pageLabel(current))}>
        {offerAccess && <ControlAccessPanel identity={identity} controlValue={controlValue} onControlValue={setControlValue} />}
        {FIRST_STEPS_PAGES.has(current) && identity.view.phase !== "loading" && <FirstSteps auth={auth} project={lastProject} visit={routeHash(state.route)} onOpen={open} />}
        <ErrorGuard page={current} fallback={<PageFailed />}>
          <ReadAuthContext.Provider value={reads}><PageContent {...page} identity={identity} controlValue={controlValue} onControlValue={setControlValue} /></ReadAuthContext.Provider>
        </ErrorGuard>
      </main>
    </div>
  </div>;
}
