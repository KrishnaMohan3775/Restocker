import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { clearSession, isExpired, loadSession, parseUtc, saveSession, toStoredSession, type StoredSession } from "@/auth/session";
import * as api from "@/lib/api";

export type AuthStatus = "checking" | "authenticated" | "anonymous";
/** Why the last session ended (shown on the login page). */
export type EndReason = "expired" | "logged_out" | null;

interface AuthContextValue {
  status: AuthStatus;
  user: api.ApiUser | null;
  /** Backend expiry of the current token (ISO-8601 UTC). */
  expiresAt: string | null;
  endReason: EndReason;
  /** Role of the session that just ended, so the login page for that role can be offered. */
  lastRole: api.Role | null;
  login: (email: string, password: string) => Promise<api.ApiUser>;
  /** Demo profile only: one-click sign-in as the role's demo account (same session handling as login). */
  demoLogin: (role: api.Role) => Promise<api.ApiUser>;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const initial = useRef<StoredSession | null>(null);
  if (initial.current === null) {
    const stored = loadSession();
    initial.current = stored && !isExpired(stored) ? stored : null;
    if (stored && !initial.current) clearSession();
  }
  const [session, setSession] = useState<StoredSession | null>(initial.current);
  const [status, setStatus] = useState<AuthStatus>(initial.current ? "checking" : "anonymous");
  const [endReason, setEndReason] = useState<EndReason>(null);
  const [lastRole, setLastRole] = useState<api.Role | null>(null);
  const sessionRef = useRef(session);
  sessionRef.current = session;

  const end = useCallback((reason: EndReason) => {
    const role = sessionRef.current?.user.role ?? null;
    clearSession();
    sessionRef.current = null;
    setSession(null);
    setStatus("anonymous");
    setEndReason(reason);
    setLastRole(role);
  }, []);

  // The API client reads the token from here and reports backend 401s (expired/revoked) back.
  useEffect(() => {
    api.configureApiAuth(() => sessionRef.current?.token ?? null, () => end("expired"));
  }, [end]);

  // A stored session is re-validated with the backend (source of truth) on page load.
  useEffect(() => {
    if (status !== "checking") return;
    const controller = new AbortController();
    api
      .fetchMe(controller.signal)
      .then((user) => {
        const current = sessionRef.current;
        if (!current) return;
        const updated = { ...current, user };
        saveSession(updated);
        setSession(updated);
        setStatus("authenticated");
      })
      .catch((error: unknown) => {
        if ((error as Error).name === "AbortError") return;
        if (error instanceof api.ApiError && error.kind === "unauthorized") return; // handler already ended it
        setStatus("authenticated"); // backend unreachable: keep the session; requests will report errors
      });
    return () => controller.abort();
  }, [status]);

  // Client-side expiry at the backend's expires_at (the backend enforces it independently).
  useEffect(() => {
    if (!session) return;
    const ms = parseUtc(session.expiresAt) - Date.now();
    const timer = window.setTimeout(() => end("expired"), Math.max(0, Math.min(ms, 2 ** 31 - 1)));
    return () => window.clearTimeout(timer);
  }, [session, end]);

  const start = useCallback((result: api.LoginResult) => {
    const stored = toStoredSession(result);
    saveSession(stored);
    sessionRef.current = stored;
    setSession(stored);
    setStatus("authenticated");
    setEndReason(null);
    return stored.user;
  }, []);

  const login = useCallback(async (email: string, password: string) => start(await api.login(email, password)), [start]);
  const demoLogin = useCallback(async (role: api.Role) => {
    if (!__DEMO_QUICK_LOGIN__) throw new Error("Demo sign-in is not enabled in this build"); // compiled out when off
    return start(await api.demoLogin(role));
  }, [start]);

  const logout = useCallback(async () => {
    try {
      await api.logout(); // revokes the token server-side (POST /api/auth/logout)
    } catch {
      /* already invalid or backend unreachable: the local session is cleared regardless */
    } finally {
      end("logged_out");
    }
  }, [end]);

  const value = useMemo<AuthContextValue>(
    () => ({ status, user: session?.user ?? null, expiresAt: session?.expiresAt ?? null, endReason, lastRole, login, demoLogin, logout }),
    [status, session, endReason, lastRole, login, demoLogin, logout],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside <AuthProvider>");
  return ctx;
}
