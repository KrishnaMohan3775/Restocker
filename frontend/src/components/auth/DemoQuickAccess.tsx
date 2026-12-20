import { AlertTriangle, Loader2, Sparkles } from "lucide-react";
import { useRef, useState } from "react";

import { ApiError, type Role } from "@/lib/api";
import { cn } from "@/lib/utils";

const ROLES: { role: Role; label: string }[] = [
  { role: "MANAGER", label: "Continue as Manager" },
  { role: "STAFF", label: "Continue as Staff" },
  { role: "NGO", label: "Continue as NGO" },
];

/**
 * One-click demo sign-in (demo profile only; never rendered in a production build). The backend signs in
 * the role's fixed demo account through the normal session mechanism; no password is in the frontend.
 * One request at a time: every button is disabled while a sign-in is in flight.
 */
export function DemoQuickAccess({ onSignIn }: { onSignIn: (role: Role) => Promise<void> }) {
  const [busy, setBusy] = useState<Role | null>(null);
  const [error, setError] = useState<string | null>(null);
  const inFlight = useRef(false);

  async function go(role: Role) {
    if (inFlight.current) return;                       // guards double clicks before re-render
    inFlight.current = true;
    setBusy(role);
    setError(null);
    try {
      await onSignIn(role);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Demo sign-in failed. Please try again.");
      inFlight.current = false;
      setBusy(null);
    }
  }

  return (
    <section aria-labelledby="demo-access-title" className="rounded-2xl border border-[#BCEEF0] bg-[#F2FBFB] p-4" data-testid="demo-quick-access">
      <h2 id="demo-access-title" className="flex items-center gap-2 text-sm font-bold text-navy">
        <Sparkles className="size-4 text-[#1F7C83]" aria-hidden /> Demo quick access
      </h2>
      <p className="mt-1 text-xs text-slate-600">Sign in instantly with a demo account. Available only on the demo database.</p>
      <div className="mt-3 grid gap-2 sm:grid-cols-3">
        {ROLES.map(({ role, label }) => (
          <button
            key={role}
            type="button"
            onClick={() => void go(role)}
            disabled={busy !== null}
            aria-busy={busy === role}
            data-testid={`demo-login-${role.toLowerCase()}`}
            className={cn(
              "inline-flex h-11 cursor-pointer items-center justify-center gap-2 rounded-xl px-3 text-sm font-semibold transition-colors",
              "bg-navy text-white hover:bg-navy/90 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-teal",
              "disabled:cursor-not-allowed disabled:opacity-60",
            )}
          >
            {busy === role && <Loader2 className="size-4 animate-spin" aria-hidden />}
            {busy === role ? "Signing in…" : label}
          </button>
        ))}
      </div>
      {error && (
        <p role="alert" className="mt-3 flex items-start gap-2 rounded-xl bg-red-50 px-3 py-2 text-sm text-red-700" data-testid="demo-login-error">
          <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden /> {error}
        </p>
      )}
    </section>
  );
}
