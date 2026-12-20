/**
 * Browser session storage for the bearer token.
 *
 * Storage choice (demo): sessionStorage.
 *  + cleared when the tab/window closes; not shared with other tabs; not sent automatically
 *    with requests (so no CSRF exposure, unlike cookies).
 *  - readable by any JavaScript running on the page, so an XSS bug could steal the token.
 *    The backend issues opaque bearer tokens in the response body and has no HttpOnly-cookie
 *    support, so a cookie-based session is not available without backend changes.
 * The token is also short-lived (backend AUTH_TOKEN_TTL_MINUTES) and revocable (logout).
 * The backend remains the source of truth: every request is re-authorized server-side.
 */

import type { ApiUser, LoginResult } from "@/lib/api";

const KEY = "restocker-session";

export interface StoredSession {
  token: string;
  expiresAt: string; // ISO-8601 with an explicit UTC designator
  user: ApiUser;
}

/** Backend timestamps are UTC without an offset ("2026-11-22T21:30:00"): mark them as UTC. */
export function parseUtc(value: string): number {
  return Date.parse(/[zZ]|[+-]\d\d:?\d\d$/.test(value) ? value : `${value}Z`);
}

export function toStoredSession(result: LoginResult): StoredSession {
  return { token: result.access_token, expiresAt: new Date(parseUtc(result.expires_at)).toISOString(), user: result.user };
}

export function isExpired(session: StoredSession, now = Date.now()): boolean {
  const at = parseUtc(session.expiresAt);
  return Number.isNaN(at) || at <= now;
}

export function loadSession(): StoredSession | null {
  try {
    const raw = window.sessionStorage.getItem(KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as StoredSession;
    if (!parsed?.token || !parsed?.user?.role || !parsed?.expiresAt) return null;
    return parsed;
  } catch {
    return null;
  }
}

export function saveSession(session: StoredSession) {
  try {
    window.sessionStorage.setItem(KEY, JSON.stringify(session));
  } catch {
    /* storage unavailable (private mode): the session lives in memory only */
  }
}

export function clearSession() {
  try {
    window.sessionStorage.removeItem(KEY);
  } catch {
    /* ignore */
  }
}
