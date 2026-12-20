import { defineConfig, devices } from "@playwright/test";

/**
 * End-to-end tests against the REAL backend (no mocks).
 * Prerequisites: backend running on VITE_API_BASE_URL with RESTOCKER_PROFILE=demo on a
 * restocker_test_demo_* clone, and the demo passwords in DEMO_MANAGER_PASSWORD / DEMO_STAFF_PASSWORD /
 * DEMO_NGO_PASSWORD (never committed). Uses the installed Microsoft Edge (channel "msedge").
 *
 * Phase 7 fix: Playwright always starts its OWN frontend on a dedicated port (E2E_FRONTEND_PORT,
 * default 5174) with the guarded API URL passed in explicitly, and never reuses a running dev server.
 * Reusing one (e.g. a demo on :5173) would send browser traffic to whatever backend that server was
 * built for, bypassing the database guard. If the port is busy the run fails instead.
 */
const API = process.env.VITE_API_BASE_URL ?? "http://127.0.0.1:5000";
const FRONTEND_PORT = Number(process.env.E2E_FRONTEND_PORT ?? 5174);
const FRONTEND = `http://127.0.0.1:${FRONTEND_PORT}`;

export default defineConfig({
  testDir: "./e2e",
  // Refuse to run unless the backend AND the frontend under test both target a restocker_test_demo_* clone.
  globalSetup: "./e2e/global-setup.ts",
  fullyParallel: false,
  workers: 1,
  timeout: 30_000,
  reporter: [["list"]],
  use: {
    baseURL: FRONTEND,
    channel: "msedge",
    trace: "off",
  },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Edge"], channel: "msedge", viewport: { width: 1440, height: 900 } } },
    { name: "mobile", use: { channel: "msedge", viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, deviceScaleFactor: 2 } },
  ],
  webServer: {
    command: `npm run dev -- --port ${FRONTEND_PORT} --strictPort`,
    url: FRONTEND,
    reuseExistingServer: false,
    env: { VITE_API_BASE_URL: API, VITE_REQUIRED_BACKEND_PROFILE: "demo", VITE_DEMO_QUICK_LOGIN: "true" },
    timeout: 60_000,
  },
});
