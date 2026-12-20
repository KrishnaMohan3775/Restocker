/**
 * Central API client for the RESTOCKER Flask backend.
 *
 * Contract (backend/README.md):
 *   success  -> { "data": ..., "count"?: n, ... }
 *   error    -> { "error": { "status": number, "message": string } }
 *   auth     -> Authorization: Bearer <access_token>   (401 = missing/invalid/expired/revoked token)
 *
 * UI components never call fetch directly; they use these functions.
 */

import { config } from "@/lib/config";

export type Role = "MANAGER" | "STAFF" | "NGO";

/** Matches backend auth.public_user(). */
export interface ApiUser {
  user_id: string;
  email: string;
  name: string | null;
  role: Role;
  ngo_id: number | null;
  is_active: boolean;
  created_at?: string | null;
}

/** Matches POST /api/auth/login -> data. */
export interface LoginResult {
  access_token: string;
  token_type: "Bearer";
  expires_at: string; // ISO-8601, UTC without offset
  user: ApiUser;
}

export interface HealthStatus {
  mysql: "ok" | "error";
  mongodb: "ok" | "error";
  profile?: "operational" | "demo";
  /** Demo profile only (Phase 6): the MySQL and auth database names in use. */
  database?: string | null;
  auth_database?: string | null;
  /** Demo profile only: one-click demo sign-in is available on this backend. */
  demo_login?: boolean;
}

export type ApiErrorKind = "unauthorized" | "forbidden" | "not_found" | "validation" | "conflict" | "server" | "network" | "config";

export class ApiError extends Error {
  readonly status: number;
  readonly kind: ApiErrorKind;

  constructor(status: number, message: string, kind?: ApiErrorKind) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.kind = kind ?? kindFor(status);
  }
}

function kindFor(status: number): ApiErrorKind {
  if (status === 401) return "unauthorized";
  if (status === 403) return "forbidden";
  if (status === 404) return "not_found";
  if (status === 400) return "validation";
  if (status === 409) return "conflict";
  return "server";
}

type UnauthorizedHandler = () => void;
let tokenProvider: () => string | null = () => null;
let onUnauthorized: UnauthorizedHandler = () => {};

/** Wired once by AuthProvider: where the token comes from and what to do when the backend rejects it. */
export function configureApiAuth(provider: () => string | null, handler: UnauthorizedHandler) {
  tokenProvider = provider;
  onUnauthorized = handler;
}

interface RequestOptions {
  method?: "GET" | "POST" | "PATCH";
  body?: unknown;
  /** false for the login call itself (no token yet; a 401 there means bad credentials, not expiry). */
  auth?: boolean;
  signal?: AbortSignal;
}

export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  if (!config.isConfigured) {
    throw new ApiError(0, "VITE_API_BASE_URL is not configured (copy frontend/.env.example to .env.local).", "config");
  }
  const { method = "GET", body, auth = true, signal } = options;
  const headers: Record<string, string> = { Accept: "application/json" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const token = auth ? tokenProvider() : null;
  if (token) headers.Authorization = `Bearer ${token}`;

  let response: Response;
  try {
    response = await fetch(`${config.apiBaseUrl}${path}`, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      signal,
    });
  } catch (error) {
    if ((error as Error).name === "AbortError") throw error;
    throw new ApiError(0, "Cannot reach the RESTOCKER server. Is the backend running?", "network");
  }

  let payload: unknown = null;
  try {
    payload = await response.json();
  } catch (error) {
    // An abort while the body is streaming must stay an abort (never a "successful" null result).
    if ((error as Error).name === "AbortError" || signal?.aborted) throw new DOMException("Aborted", "AbortError");
    payload = null;
  }

  if (response.ok && payload === null) {
    throw new ApiError(response.status, "The server returned an unreadable response.", "server");
  }

  if (!response.ok) {
    const message =
      (payload as { error?: { message?: string } } | null)?.error?.message ?? `Request failed (${response.status})`;
    if (response.status === 401 && auth && token) onUnauthorized(); // session expired or revoked
    throw new ApiError(response.status, message);
  }
  return payload as T;
}

// ------------------------------------------------------------------ auth endpoints (backend routes_auth.py)

export async function login(email: string, password: string): Promise<LoginResult> {
  const res = await request<{ data: LoginResult }>("/api/auth/login", {
    method: "POST",
    body: { email, password },
    auth: false,
  });
  return res.data;
}

/** Demo profile only: sign in as the fixed demo account of a role (no password leaves or enters the browser). */
export async function demoLogin(role: Role): Promise<LoginResult> {
  const res = await request<{ data: LoginResult }>("/api/auth/demo-login", { method: "POST", body: { role }, auth: false });
  return res.data;
}

export async function logout(): Promise<void> {
  await request<{ data: { logged_out: boolean } }>("/api/auth/logout", { method: "POST" });
}

export async function fetchMe(signal?: AbortSignal): Promise<ApiUser> {
  const res = await request<{ data: ApiUser }>("/api/auth/me", { signal });
  return res.data;
}

export async function fetchHealth(signal?: AbortSignal): Promise<HealthStatus> {
  const res = await request<{ data: HealthStatus }>("/api/health", { auth: false, signal });
  return res.data;
}
