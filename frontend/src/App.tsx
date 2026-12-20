import { lazy, Suspense, type ReactNode } from "react";
import { BrowserRouter, Route, Routes } from "react-router-dom";

import { AuthProvider } from "@/auth/AuthProvider";
import { ProtectedRoute } from "@/auth/ProtectedRoute";
import { AppLayout } from "@/components/layout/AppLayout";
import { LoginPage } from "@/pages/LoginPage";
import { LoadingState } from "@/components/feedback/LoadingState";
import { RoleSelectPage } from "@/pages/RoleSelectPage";
import { NotFoundPage, UnauthorizedPage } from "@/pages/StatusPages";
import { WelcomePage } from "@/pages/WelcomePage";
import { ThemeProvider } from "@/theme/ThemeProvider";

// Manager modules (charts, map) are code-split: onboarding and other roles do not download them.
const ManagerDashboard = lazy(() => import("@/pages/manager/ManagerDashboard").then((m) => ({ default: m.ManagerDashboard })));
const InventoryPage = lazy(() => import("@/pages/manager/InventoryPage").then((m) => ({ default: m.InventoryPage })));
const ForecastsPage = lazy(() => import("@/pages/manager/ForecastsPage").then((m) => ({ default: m.ForecastsPage })));
const RiskPage = lazy(() => import("@/pages/manager/RiskPage").then((m) => ({ default: m.RiskPage })));
const MarkdownsPage = lazy(() => import("@/pages/manager/MarkdownsPage").then((m) => ({ default: m.MarkdownsPage })));
const DonationsPage = lazy(() => import("@/pages/manager/DonationsPage").then((m) => ({ default: m.DonationsPage })));
const NgoNetworkPage = lazy(() => import("@/pages/manager/NgoNetworkPage").then((m) => ({ default: m.NgoNetworkPage })));
const AnalyticsPage = lazy(() => import("@/pages/manager/AnalyticsPage").then((m) => ({ default: m.AnalyticsPage })));
const WorkflowPage = lazy(() => import("@/pages/manager/WorkflowPage").then((m) => ({ default: m.WorkflowPage })));
// Staff modules (Phase 5.3).
const StaffDashboard = lazy(() => import("@/pages/staff/StaffDashboard").then((m) => ({ default: m.StaffDashboard })));
const StaffInventoryPage = lazy(() => import("@/pages/staff/StaffInventoryPage").then((m) => ({ default: m.StaffInventoryPage })));
const AtRiskPage = lazy(() => import("@/pages/staff/AtRiskPage").then((m) => ({ default: m.AtRiskPage })));
const FlagsPage = lazy(() => import("@/pages/staff/FlagsPage").then((m) => ({ default: m.FlagsPage })));
const ActivityPage = lazy(() => import("@/pages/staff/ActivityPage").then((m) => ({ default: m.ActivityPage })));
// NGO modules (Phase 5.4).
const NgoDashboard = lazy(() => import("@/pages/ngo/NgoDashboard").then((m) => ({ default: m.NgoDashboard })));
const OffersPage = lazy(() => import("@/pages/ngo/OffersPage").then((m) => ({ default: m.OffersPage })));
const PickupsPage = lazy(() => import("@/pages/ngo/PickupsPage").then((m) => ({ default: m.PickupsPage })));
const HistoryPage = lazy(() => import("@/pages/ngo/HistoryPage").then((m) => ({ default: m.HistoryPage })));
const ImpactPage = lazy(() => import("@/pages/ngo/ImpactPage").then((m) => ({ default: m.ImpactPage })));

const page = (el: ReactNode) => <Suspense fallback={<LoadingState label="Loading module…" />}>{el}</Suspense>;

/**
 * Routes. Each role area is guarded by ProtectedRoute (role from the backend session) and
 * rendered inside the shared AppLayout. Later phases add child routes per role area.
 */
export default function App() {
  return (
    <ThemeProvider>
      <AuthProvider>
        <BrowserRouter>
          <Routes>
            <Route path="/" element={<WelcomePage />} />
            <Route path="/roles" element={<RoleSelectPage />} />
            <Route path="/login/:role" element={<LoginPage />} />
            <Route path="/unauthorized" element={<UnauthorizedPage />} />

            <Route element={<ProtectedRoute role="MANAGER" />}>
              <Route path="/manager" element={<AppLayout />}>
                <Route index element={page(<ManagerDashboard />)} />
                <Route path="inventory" element={page(<InventoryPage />)} />
                <Route path="forecasts" element={page(<ForecastsPage />)} />
                <Route path="risk" element={page(<RiskPage />)} />
                <Route path="markdowns" element={page(<MarkdownsPage />)} />
                <Route path="donations" element={page(<DonationsPage />)} />
                <Route path="workflow" element={page(<WorkflowPage />)} />
                <Route path="ngos" element={page(<NgoNetworkPage />)} />
                <Route path="analytics" element={page(<AnalyticsPage />)} />
              </Route>
            </Route>
            <Route element={<ProtectedRoute role="STAFF" />}>
              <Route path="/staff" element={<AppLayout />}>
                <Route index element={page(<StaffDashboard />)} />
                <Route path="inventory" element={page(<StaffInventoryPage />)} />
                <Route path="at-risk" element={page(<AtRiskPage />)} />
                <Route path="flags" element={page(<FlagsPage />)} />
                <Route path="activity" element={page(<ActivityPage />)} />
              </Route>
            </Route>
            <Route element={<ProtectedRoute role="NGO" />}>
              <Route path="/ngo" element={<AppLayout />}>
                <Route index element={page(<NgoDashboard />)} />
                <Route path="offers" element={page(<OffersPage />)} />
                <Route path="pickups" element={page(<PickupsPage />)} />
                <Route path="history" element={page(<HistoryPage />)} />
                <Route path="impact" element={page(<ImpactPage />)} />
              </Route>
            </Route>

            <Route path="*" element={<NotFoundPage />} />
          </Routes>
        </BrowserRouter>
      </AuthProvider>
    </ThemeProvider>
  );
}
