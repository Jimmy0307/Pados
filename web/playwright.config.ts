import { defineConfig, devices } from "@playwright/test";

// PADOS_WEB_PORT moves the Vite dev server (vite.config.ts reads the same variable) when 5173 is taken; unset, 5173.
const webPort = Number(process.env.PADOS_WEB_PORT || 5173);
const webUrl = `http://127.0.0.1:${webPort}`;
// With E2E_PROGRAM (scripts/dogfood/installation.py) a live run opens the pages of an installed PADOS at its own address, and no Vite
// starts. The live specs open "operator.html" without a slash in front, so that both addresses work.
const installedUrl = process.env.E2E_PROGRAM ? `${process.env.PADOS_WEB_BACKEND_URL}/ui/` : undefined;

// On Windows, Chromium picks random local ports. One that was used a moment ago is then refused at times (ERR_ADDRESS_IN_USE,
// ERR_NO_BUFFER_SPACE), and a page of the many small files of the dev server stays empty or without its style. Measured with Chromium 151:
// 26 of 29,775 requests refused, and 0 of 29,921 with these arguments. The version keeps the feature off; Chromium takes only the last list
// of a switch, so the one feature that Playwright turns on is named again, and its own list of disabled features stays.
const portArguments = process.platform === "win32"
  ? ["--enable-features=CDPScreenshotNewSurface,TcpPortRandomizationWin:TcpPortRandomizationWinVersionMinimum/99"]
  : [];

export default defineConfig({
  testDir: "./e2e",
  timeout: 30_000,
  fullyParallel: true,
  reporter: [["list"], ["html", { outputFolder: "playwright-report", open: "never" }]],
  use: {
    baseURL: installedUrl ?? webUrl,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    video: "retain-on-failure",
    ...devices["Desktop Chrome"],
    launchOptions: { args: portArguments },
  },
  webServer: installedUrl ? undefined : {
    command: "npm run dev -- --host 127.0.0.1",
    // The startup readiness condition (vite-dev-readiness.ts): entries transformed, dependency optimizer finished.
    url: `${webUrl}/__pados/dev-ready`,
    reuseExistingServer: !process.env.CI,
    timeout: 30_000,
  },
});
