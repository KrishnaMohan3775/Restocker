import { Navigate, Outlet, useLocation } from "react-router-dom";

import { useAuth } from "@/auth/AuthProvider";
import { slugFromRole } from "@/auth/roles";
import { LoadingState } from "@/components/feedback/LoadingState";
import type { Role } from "@/lib/api";

/**
 * Route guard. UI-level only: the backend re-authorizes every API call, so this guard exists
 * for navigation and user experience, not as the security boundary.
 *   - no session            -> login page of the required role (returns here after login)
 *   - session, wrong role   -> /unauthorized
 */
export function ProtectedRoute({ role }: { role: Role }) {
  const { status, user, endReason } = useAuth();
  const location = useLocation();

  if (status === "checking") return <LoadingState fullScreen label="Restoring your session…" />;
  if (status === "anonymous" || !user) {
    const reason = endReason === "expired" ? "?reason=expired" : "";
    return <Navigate to={`/login/${slugFromRole(role)}${reason}`} replace state={{ from: location.pathname }} />;
  }
  if (user.role !== role) {
    return <Navigate to="/unauthorized" replace state={{ attempted: location.pathname }} />;
  }
  return <Outlet />;
}
