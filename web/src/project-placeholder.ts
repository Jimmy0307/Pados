// SPDX-License-Identifier: AGPL-3.0-only
import type { Translate } from "./i18n";

/** The project selector's placeholder: loading, failed and empty are different states, and empty says what to do. */
export function projectPlaceholder(state: { loaded: boolean; failed: boolean; count: number }, t: Translate): string | null {
  if (state.count > 0) return null;
  if (!state.loaded) return t("corpus.project.loading");
  if (state.failed) return t("corpus.project.failed");
  return t("corpus.project.none");
}
