// SPDX-License-Identifier: AGPL-3.0-only
// Usability walkthrough: a local user who opens the web root lands on the Remote sign-in and needs a way to the local
// console; an empty project list must say how to create a project instead of "Loading projects…" forever.
import { createElement, type ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { LocaleContext, translator } from "./i18n";
import { projectPlaceholder } from "./project-placeholder";
import { LocalConsoleHint } from "./remote-console";
const en = translator("en");
const zh = translator("zh-TW");

/** The existing English assertions render with the English locale; the zh-TW default has its own test below. */
function renderEn(element: ReactElement): string {
  return renderToStaticMarkup(createElement(LocaleContext.Provider, { value: "en" }, element));
}


describe("local entry points", () => {
  it("offers the local operator console from the Remote sign-in", () => {
    const html = renderEn(createElement(LocalConsoleHint));
    expect(html).toContain('href="/operator.html"');
    expect(html).toMatch(/this computer/);
    expect(html).toMatch(/Remote Operations/);
  });

  it("tells an empty, a failed and a loading project list apart", () => {
    expect(projectPlaceholder({ loaded: false, failed: false, count: 0 }, en)).toBe("Loading projects…");
    expect(projectPlaceholder({ loaded: true, failed: false, count: 0 }, en)).toMatch(/pados project create/);
    expect(projectPlaceholder({ loaded: true, failed: true, count: 0 }, en)).toMatch(/could not be loaded/);
    expect(projectPlaceholder({ loaded: true, failed: false, count: 2 }, en)).toBeNull();
    expect(projectPlaceholder({ loaded: true, failed: false, count: 0 }, zh)).toMatch(/還沒有專案.*pados project create/);
  });
});
