import { ArrowLeft, CheckCircle2, Info, ServerCrash } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, Navigate, useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";

import { useAuth } from "@/auth/AuthProvider";
import { homeFor, isAllowedPath, ROLE_LABEL, roleFromSlug } from "@/auth/roles";
import { DemoQuickAccess } from "@/components/auth/DemoQuickAccess";
import { LoginForm } from "@/components/auth/LoginForm";
import { BrowserWindow } from "@/components/illustrations/BrowserWindow";
import { OnboardingFrame } from "@/components/layout/OnboardingFrame";
import { fetchHealth, type HealthStatus } from "@/lib/api";
import { config, DEMO_EMAILS } from "@/lib/config";

type Backend = { state: "checking" } | { state: "ok"; health: HealthStatus } | { state: "wrong-profile"; health: HealthStatus } | { state: "down" };

function useBackendStatus(): Backend {
  const [status, setStatus] = useState<Backend>({ state: "checking" });
  useEffect(() => {
    const controller = new AbortController();
    fetchHealth(controller.signal)
      .then((health) => {
        const required = config.requiredBackendProfile;
        setStatus(required && health.profile !== required ? { state: "wrong-profile", health } : { state: "ok", health });
      })
      .catch((error: Error) => {
        if (error.name !== "AbortError") setStatus({ state: "down" });
      });
    return () => controller.abort();
  }, []);
  return status;
}

export function LoginPage() {
  const { role: slug } = useParams();
  const role = roleFromSlug(slug);
  const { status, user, login, demoLogin, endReason } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [params] = useSearchParams();
  const backend = useBackendStatus();

  if (!role) return <Navigate to="/roles" replace />;
  if (status === "authenticated" && user) return <Navigate to={homeFor(user.role)} replace />;

  const from = (location.state as { from?: string } | null)?.from;
  const expired = params.get("reason") === "expired" || endReason === "expired";

  async function submit(email: string, password: string) {
    const signedIn = await login(email, password);
    // The backend role decides where the user goes; a "from" target is honoured only within that role's area.
    navigate(isAllowedPath(signedIn.role, from) ? from : homeFor(signedIn.role), { replace: true });
  }

  return (
    <OnboardingFrame>
      <div className="mx-auto w-full max-w-md px-4 pb-16 sm:px-0">
        <Link
          to="/roles"
          className="inline-flex items-center gap-2 rounded-lg px-1 py-1 text-sm font-semibold text-navy/80 hover:text-navy dark:text-white/80 dark:hover:text-white"
        >
          <ArrowLeft className="size-4" aria-hidden /> Back to role selection
        </Link>
        <BrowserWindow url={`restocker / sign in / ${ROLE_LABEL[role].toLowerCase()}`} className="rs-rise mt-4">
          <div className="flex flex-col gap-6 bg-white px-6 py-8 sm:px-8">
            <div>
              <p className="text-xs font-bold uppercase tracking-[0.2em] text-[#1F7C83]">{ROLE_LABEL[role]} sign in</p>
              <h1 className="mt-1.5 text-2xl font-extrabold text-navy">Welcome back</h1>
              <p className="mt-1 text-sm text-slate-600">Sign in with your RESTOCKER {ROLE_LABEL[role]} account.</p>
            </div>

            {expired && (
              <p role="status" className="flex items-start gap-2 rounded-xl bg-amber-50 px-3.5 py-3 text-sm text-amber-800">
                <Info className="mt-0.5 size-4 shrink-0" aria-hidden /> Your session has ended. Please sign in again.
              </p>
            )}
            {!expired && endReason === "logged_out" && (
              <p role="status" className="flex items-start gap-2 rounded-xl bg-emerald-50 px-3.5 py-3 text-sm text-emerald-800">
                <CheckCircle2 className="mt-0.5 size-4 shrink-0" aria-hidden /> You have been signed out.
              </p>
            )}
            {backend.state === "down" && (
              <p role="alert" className="flex items-start gap-2 rounded-xl bg-red-50 px-3.5 py-3 text-sm text-red-700">
                <ServerCrash className="mt-0.5 size-4 shrink-0" aria-hidden />
                Cannot reach the RESTOCKER server at {config.apiBaseUrl || "(VITE_API_BASE_URL not set)"}. Start the backend with
                RESTOCKER_PROFILE=demo.
              </p>
            )}
            {backend.state === "wrong-profile" && (
              <p role="alert" className="flex items-start gap-2 rounded-xl bg-red-50 px-3.5 py-3 text-sm text-red-700">
                <ServerCrash className="mt-0.5 size-4 shrink-0" aria-hidden />
                The backend is running the “{backend.health.profile ?? "unknown"}” profile. This frontend only signs in to the
                “{config.requiredBackendProfile}” profile — restart the backend with RESTOCKER_PROFILE={config.requiredBackendProfile}.
              </p>
            )}

            {/* __DEMO_QUICK_LOGIN__ is a compile-time constant (VITE_DEMO_QUICK_LOGIN=true): when false the build
                contains none of this. The backend must ALSO report demo_login (explicit flag, demo profile). */}
            {__DEMO_QUICK_LOGIN__ && backend.state === "ok" && backend.health.demo_login === true && (
              <DemoQuickAccess
                onSignIn={async (demoRole) => {
                  const signedIn = await demoLogin(demoRole);
                  navigate(homeFor(signedIn.role), { replace: true });
                }}
              />
            )}

            <LoginForm key={role} defaultEmail={DEMO_EMAILS[role]} onSubmit={submit} disabled={backend.state === "wrong-profile"} />

            {backend.state === "ok" && (
              <p className="flex items-center gap-2 text-xs text-slate-500" data-testid="backend-profile">
                <span className="size-2 rounded-full bg-emerald-500" aria-hidden /> Connected · {backend.health.profile} database
              </p>
            )}
          </div>
        </BrowserWindow>
      </div>
    </OnboardingFrame>
  );
}
