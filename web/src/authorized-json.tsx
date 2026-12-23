// SPDX-License-Identifier: AGPL-3.0-only
// One read of the console's own /api projections. The server answers a paired browser or the control token only, so
// before either exists nothing is asked for and the page shows the pairing prompt instead of data.
import { createContext, useContext, useEffect } from "react";
import { apiFailureText, toApiError } from "./api";
import { authorizedInit, hasControlAuth, isSessionAuth, type ControlAuth } from "./control-auth";
import { requestJson } from "./http";
import { useT } from "./i18n";
import { isSessionLost } from "./identity";
import { useResource } from "./useResource";

export const ReadAuthContext = createContext<{ auth: ControlAuth; onSessionLost?: (error: unknown) => void }>({ auth: "" });

export type JsonRead<T> = { data: T | null; loading: boolean; error: string | null };

export function useJson<T>(path: string): JsonRead<T> {
  const t = useT();
  const { auth, onSessionLost } = useContext(ReadAuthContext);
  const allowed = hasControlAuth(auth);
  // The session's cookie travels by itself: a new CSRF token alone is not a reason to read again.
  const caller = isSessionAuth(auth) ? `session:${auth.deviceId ?? ""}` : auth;
  const read = useResource<T>(`${caller} ${path}`, () => requestJson<T>(path, authorizedInit(auth)), allowed);
  const lost = allowed && isSessionLost(read.error) ? read.error : null;
  useEffect(() => { if (lost) onSessionLost?.(lost); }, [lost, onSessionLost]);
  if (!allowed) return { data: null, loading: false, error: t("auth.required") };
  return { data: read.data, loading: read.loading, error: read.error ? apiFailureText(toApiError(read.error), t) : null };
}
