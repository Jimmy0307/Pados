// SPDX-License-Identifier: AGPL-3.0-only
// A message kept in state (a notice, a failure): rendered with the page's current locale each time it is shown, so
// switching the language also changes a notice that is already on the page.
import type { MessageKey, Params, Translate } from "../i18n";

export type Message = { readonly render: (t: Translate) => string };

export function message(render: (t: Translate) => string): Message {
  return { render };
}

export function say(key: MessageKey, params?: Params): Message {
  return message((t) => t(key, params));
}
