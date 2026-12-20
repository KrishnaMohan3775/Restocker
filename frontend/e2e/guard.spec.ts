import { expect, test } from "@playwright/test";

import { evaluateTargets } from "./global-setup";

/**
 * Regression tests for the E2E safety guard's decision (pure function, no network, no database).
 * Includes the Phase 7 defect: a frontend built for a different backend than the guarded one.
 */
const API = "http://127.0.0.1:5055";
const SAFE = { profile: "demo", database: "restocker_test_demo_x", auth_database: "restocker_test_demo_x_auth" };
const cfg = (url: string) => `import.meta.env = {"BASE_URL": "/", "VITE_API_BASE_URL": "${url}", "VITE_REQUIRED_BACKEND_PROFILE": "demo"};`;

test.describe("E2E guard decision", () => {
  test.beforeEach(() => {
    test.skip(test.info().project.name !== "desktop", "pure logic: runs once");
  });

  test("allows only a test clone with a frontend built for the same backend", () => {
    expect(evaluateTargets(API, SAFE, cfg(API))).toEqual([]);
  });

  const unsafe: [string, Parameters<typeof evaluateTargets>[1], string | null][] = [
    ["presentation database", { profile: "demo", database: "restocker_demo", auth_database: "restocker_demo_auth" }, cfg(API)],
    ["operational profile", { profile: "operational" }, cfg(API)],
    ["test MySQL clone with the demo auth database", { ...SAFE, auth_database: "restocker_demo_auth" }, cfg(API)],
    ["unverified auth database (null)", { ...SAFE, auth_database: null }, cfg(API)],
    ["synthetic database", { ...SAFE, database: "restocker_synthetic_v2" }, cfg(API)],
    ["backend unreachable", null, cfg(API)],
    ["frontend built for another backend (reused demo dev server)", SAFE, cfg("http://127.0.0.1:5000")],
    ["frontend config unreadable", SAFE, null],
    ["frontend config without an API URL", SAFE, "export const x = 1;"],
  ];
  for (const [name, health, source] of unsafe) {
    test(`refuses: ${name}`, () => {
      expect(evaluateTargets(API, health, source).length).toBeGreaterThan(0);
    });
  }
});
