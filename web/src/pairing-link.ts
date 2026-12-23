// SPDX-License-Identifier: AGPL-3.0-only
// The Start menu entry of the Windows installer opens this page with a one-time pairing code after "#"
// (src/pados/install/desktop.py). The part after "#" is never sent to a server.
import { isCompletePairingCode, normalizePairingCode } from "./identity";

const PREFIX = "#pair=";

type Place = Pick<Location, "hash" | "pathname" | "search">;
type Past = Pick<History, "replaceState">;

/** Opened from the Start menu: show the Control Center, where projects are made, instead of the document workspace. */
export function openedByPairingLink(place: Pick<Location, "hash"> = window.location): boolean {
  return place.hash.startsWith(PREFIX);
}

/** The code in the address, once: it is taken out of the address and the browser history before it is used. */
export function takePairingCode(place: Place = window.location, past: Past = window.history): string {
  if (!openedByPairingLink(place)) return "";
  const code = normalizePairingCode(place.hash.slice(PREFIX.length));
  past.replaceState(null, "", place.pathname + place.search);
  return isCompletePairingCode(code) ? code : "";
}
