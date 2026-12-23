// SPDX-License-Identifier: AGPL-3.0-only
// Text a person typed and has not sent yet. One watcher for every page: it remembers the fields that were edited and
// answers, when the person is about to leave, whether one of them still holds words that were never submitted. It keeps
// the fields only while the page is open and never copies their text anywhere else. A search box, a sign-in field and
// anything inside data-guard="off" do not count.
type TextField = HTMLInputElement | HTMLTextAreaElement;
type Seen = { before: string; sent?: string };

const TEXT_TYPES = new Set(["text", "url", "email", "tel", "number"]);
const EXCLUDED = '[data-guard="off"], [role="search"]';

function textField(target: EventTarget | null): TextField | null {
  if (target instanceof HTMLTextAreaElement) return target.closest(EXCLUDED) ? null : target;
  if (!(target instanceof HTMLInputElement) || !TEXT_TYPES.has(target.type)) return null;
  // A single box outside a form is a filter, unless it says otherwise.
  if (!target.form && !target.closest('[data-guard="on"]')) return null;
  return target.closest(EXCLUDED) ? null : target;
}

export type UnsavedWatcher = { hasUnsaved: (within?: string) => boolean; stop: () => void };

/** A submitted value counts as saved, unless its form now shows a failure. */
function isUnsaved(field: TextField, seen: Seen): boolean {
  if (!field.isConnected || !field.value.trim() || field.value === seen.before) return false;
  return field.value !== seen.sent || Boolean(field.form?.querySelector('[role="alert"]'));
}

export function watchUnsaved(root: Document): UnsavedWatcher {
  const fields = new Map<TextField, Seen>();
  const remember = (event: Event): void => {
    const field = textField(event.target);
    if (!field || fields.has(field)) return;
    for (const known of fields.keys()) if (!known.isConnected) fields.delete(known);
    fields.set(field, { before: event.type === "focusin" ? field.value : field.defaultValue });
  };
  const submitted = (event: Event): void => {
    for (const [field, seen] of fields) if (field.form === event.target) fields.set(field, { ...seen, sent: field.value });
  };
  root.addEventListener("focusin", remember, true);
  root.addEventListener("input", remember, true);
  root.addEventListener("submit", submitted, true);
  return {
    hasUnsaved: (within) => [...fields].some(([field, seen]) => (!within || Boolean(field.closest(within))) && isUnsaved(field, seen)),
    stop: () => {
      root.removeEventListener("focusin", remember, true);
      root.removeEventListener("input", remember, true);
      root.removeEventListener("submit", submitted, true);
    },
  };
}
