// SPDX-License-Identifier: AGPL-3.0-only
// Review findings: the inbox's "Open" for a result acceptance pointed at an API route (/remote/v1/approvals), not a
// page where a person can decide; and page links were absolute ("/operator.html"), which leave a sub-path build
// (base "/Pados/").
import { createElement, type ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { LocaleContext, translator } from "./i18n";
import { inboxAction, pageHref, remoteInitialView } from "./page-links";
import { ActionsSignInHint, LocalConsoleHint } from "./remote-console";
const en = translator("en");
const zh = translator("zh-TW");

/** The existing English assertions render with the English locale; the zh-TW default has its own test below. */
function renderEn(element: ReactElement): string {
  return renderToStaticMarkup(createElement(LocaleContext.Provider, { value: "en" }, element));
}


describe("page links under any base", () => {
  it.each([
    ["/", "/", "/operator.html"],
    ["/Pados/", "/Pados/", "/Pados/operator.html"],
    ["/Pados", "/Pados/", "/Pados/operator.html"],
    ["./", "./", "./operator.html"],
  ])("base %s", (base, remote, operator) => {
    expect(pageHref("remote", base)).toBe(remote);
    expect(pageHref("operator", base)).toBe(operator);
    expect(pageHref("remote", base, { view: "actions" })).toBe(`${remote}?view=actions`);
  });

  it("links the local console under the build's base", () => {
    expect(renderEn(createElement(LocalConsoleHint, { base: "/Pados/" }))).toContain('href="/Pados/operator.html"');
    expect(renderEn(createElement(LocalConsoleHint, { base: "/" }))).toContain('href="/operator.html"');
  });

  it("has no absolute page links left in the console sources", () => {
    // Vite's typed glob: no Node API types are needed (a fresh `npm ci` has none).
    const sources = import.meta.glob("./*.tsx", { query: "?raw", import: "default", eager: true }) as Record<string, string>;
    expect(Object.keys(sources).length).toBeGreaterThan(5);
    for (const [name, text] of Object.entries(sources)) {
      expect(text, name).not.toMatch(/href="\/[^"]*\.html/);
      expect(text, name).not.toMatch(/href=\{?["'`]\/(operator|remote|index)\.html/);
    }
  });
});

describe("the Remote console deep link", () => {
  it("opens the requested view, and only a known one", () => {
    expect(remoteInitialView("?view=actions")).toBe("actions");
    expect(remoteInitialView("?view=tasks&x=1")).toBe("tasks");
    expect(remoteInitialView("?view=<script>")).toBe("map");
    expect(remoteInitialView("")).toBe("map");
  });

  it("tells a person what they need before they can decide", () => {
    const html = renderEn(createElement(ActionsSignInHint));
    expect(html).toMatch(/Actions view opens/);
    expect(html).toMatch(/PADOS_REMOTE_CONFIG/);
    expect(html).toMatch(/WebAuthn device/);
    expect(html).toMatch(/Register this device/);
  });
});

describe("where an inbox item is acted on", () => {
  it("sends a result to the decisions page, where the person's key decides it", () => {
    const action = inboxAction({ surface: "CONTROL_CENTER", view: "decisions", approval_id: "ap9", needs: ["PAIRED_BROWSER", "SECURITY_KEY"] }, "x", "/", en);
    expect(action).toMatchObject({ kind: "link", href: "#/decisions", label: "Decide", hint: expect.stringContaining("your security key") });
  });

  it("links an item of the Remote console with its prerequisites", () => {
    const action = inboxAction({ surface: "REMOTE_CONSOLE", view: "actions", approval_id: "ap9",
      needs: ["REMOTE_SIGN_IN", "ENROLLED_WEBAUTHN_DEVICE"] }, "/remote/v1/approvals", "/Pados/", en);
    expect(action).toMatchObject({ kind: "link", href: "/Pados/?view=actions" });
    expect(action.kind === "link" && action.hint).toMatch(/sign in .*WebAuthn device enrolled/);
    expect(JSON.stringify(action)).not.toContain("/remote/v1/approvals");
    expect(inboxAction({ surface: "REMOTE_CONSOLE", view: "actions", needs: ["ENROLLED_WEBAUTHN_DEVICE"] }, "x", "/", zh))
      .toMatchObject({ kind: "link", href: "/?view=actions", label: "在 Remote 主控台開啟", hint: expect.stringContaining("WebAuthn 裝置") });
  });

  it("reviews a work package approval in the Control Center", () => {
    expect(inboxAction({ surface: "CONTROL_CENTER", view: "approvals", approval_id: "ap8", needs: ["CONTROL_TOKEN"] },
      "/control/approvals/ap8", "/", en)).toMatchObject({ kind: "in-console", approvalId: "ap8" });
  });

  it("shows an API-only item as a reference, never as a broken link", () => {
    expect(inboxAction({ surface: "API", path: "/control/projects/p1" }, "/control/projects/p1", "/", en))
      .toMatchObject({ kind: "reference", path: "/control/projects/p1" });
    expect(inboxAction(undefined, "/product-loop/runs/r1", "/", en)).toMatchObject({ kind: "reference" });
  });
});
