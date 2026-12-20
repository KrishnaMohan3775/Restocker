/** Runtime configuration from Vite environment variables (see .env.example). */

const raw = import.meta.env.VITE_API_BASE_URL as string | undefined;

export const config = {
  /** Backend origin, e.g. http://127.0.0.1:5000 (the backend must run with RESTOCKER_PROFILE=demo). */
  apiBaseUrl: raw ? raw.replace(/\/+$/, "") : "",
  isConfigured: Boolean(raw),
  /** Sign-in is refused unless GET /api/health reports this profile ("" disables the check). */
  requiredBackendProfile: (import.meta.env.VITE_REQUIRED_BACKEND_PROFILE as string | undefined) ?? "demo",
} as const;

/** Demo account e-mails (public identifiers, prefilled on the login forms). Passwords are never stored here. */
export const DEMO_EMAILS = {
  MANAGER: "manager@restocker.demo",
  STAFF: "staff@restocker.demo",
  NGO: "ngo@restocker.demo",
} as const;
