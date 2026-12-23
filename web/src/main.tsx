// SPDX-License-Identifier: AGPL-3.0-only
// The entry of the operator page (operator.html): the page's language, its styles and the Control Center.
import type { ReactElement } from "react";
import { createRoot } from "react-dom/client";
import { ControlCenter } from "./control-center";
import { LocaleContext } from "./i18n";
import { SetLocaleContext, usePageLocale } from "./i18n/page-locale";
import "./theme.css";
import "./tokens.css";
import "./styles.css";
import "./work.css";
import "./shell.css";

function Root(): ReactElement {
  // Kept in this browser (preferences.ts).
  const [locale, setLocale] = usePageLocale();
  return <LocaleContext.Provider value={locale}><SetLocaleContext.Provider value={setLocale}><ControlCenter /></SetLocaleContext.Provider></LocaleContext.Provider>;
}

createRoot(document.getElementById("root")!).render(<Root />);
