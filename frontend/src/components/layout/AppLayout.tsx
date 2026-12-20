import { useEffect, useState } from "react";
import { Outlet, useLocation, useNavigate } from "react-router-dom";

import { useAuth } from "@/auth/AuthProvider";
import { slugFromRole } from "@/auth/roles";
import { ErrorBoundary } from "@/components/feedback/ErrorBoundary";
import { Sidebar } from "@/components/layout/Sidebar";
import { Topbar } from "@/components/layout/Topbar";
import { titleFor } from "@/navigation";

const COLLAPSE_KEY = "restocker-sidebar-collapsed";

/** Authenticated shell: sidebar (collapsible on desktop, drawer on mobile) + top bar + page outlet. */
export function AppLayout() {
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [collapsed, setCollapsed] = useState(() => {
    try {
      return window.localStorage.getItem(COLLAPSE_KEY) === "1";
    } catch {
      return false;
    }
  });
  const [mobileOpen, setMobileOpen] = useState(false);

  useEffect(() => setMobileOpen(false), [location.pathname]);

  if (!user) return null; // ProtectedRoute guarantees a user; defensive only

  const toggleCollapsed = () =>
    setCollapsed((c) => {
      try {
        window.localStorage.setItem(COLLAPSE_KEY, c ? "0" : "1");
      } catch {
        /* ignore */
      }
      return !c;
    });

  async function handleLogout() {
    const role = user!.role;
    await logout();
    navigate(`/login/${slugFromRole(role)}`, { replace: true });
  }

  return (
    <div className="flex min-h-screen bg-background">
      <Sidebar role={user.role} collapsed={collapsed} onToggleCollapsed={toggleCollapsed} mobileOpen={mobileOpen} onCloseMobile={() => setMobileOpen(false)} />
      <div className="flex min-w-0 flex-1 flex-col">
        <Topbar title={titleFor(user.role, location.pathname)} user={user} onOpenMenu={() => setMobileOpen(true)} onLogout={handleLogout} />
        <main className="rs-page mx-auto w-full max-w-7xl flex-1 px-4 py-6 sm:px-6 lg:px-8" key={location.pathname}>
          <ErrorBoundary resetKey={location.pathname}>
            <Outlet />
          </ErrorBoundary>
        </main>
      </div>
    </div>
  );
}
