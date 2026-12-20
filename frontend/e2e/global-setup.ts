import type { FullConfig } from "@playwright/test";

/**
 * E2E safety guard (Phase 6, strengthened in Phase 7). Every spec signs in (writing auth sessions) and
 * several change state, so the whole suite refuses to run unless:
 *   1. the backend is in the demo profile and reports a restocker_test_demo_* MySQL database and a
 *      verified restocker_test_demo_*_auth MongoDB database (names checked, not merely the profile);
 *   2. the frontend the browser will use is built for exactly that backend: the API URL Vite inlines
 *      into the served src/lib/config.ts must equal the guarded VITE_API_BASE_URL. (Phase 7 defect: a
 *      reused dev server built for another backend — e.g. the demo on :5173 -> restocker_demo — passed
 *      the backend check while the browser talked to the presentation database.)
 */
const TEST_CLONE = /^restocker_test_demo_[a-z0-9_]+$/;
const TEST_AUTH = /^restocker_test_demo_[a-z0-9_]+_auth$/;

export interface Health { profile?: string; database?: string | null; auth_database?: string | null }

/** Pure decision (unit-tested in guard.spec.ts): the list of reasons to refuse; empty = safe. */
export function evaluateTargets(api: string, health: Health | null, frontendConfigSource: string | null): string[] {
  const problems: string[] = [];
  if (!health) return [`cannot read ${api}/api/health`];
  if (health.profile !== "demo") problems.push(`profile is ${JSON.stringify(health.profile)}, expected "demo"`);
  if (!health.database || !TEST_CLONE.test(health.database)) {
    problems.push(`MySQL database is ${JSON.stringify(health.database ?? null)}, expected a restocker_test_demo_* clone`);
  }
  if (!health.auth_database || !TEST_AUTH.test(health.auth_database)) {
    problems.push(`auth database is ${JSON.stringify(health.auth_database ?? null)}, expected restocker_test_demo_*_auth`);
  }
  if (frontendConfigSource == null) {
    problems.push("cannot read the frontend's src/lib/config.ts to confirm its API URL");
  } else {
    const m = frontendConfigSource.match(/"VITE_API_BASE_URL":\s*"([^"]*)"/);
    if (!m) problems.push("the frontend does not expose VITE_API_BASE_URL in its config module");
    else if (m[1] !== api) problems.push(`the frontend under test calls ${m[1]}, not the guarded backend ${api}`);
  }
  return problems;
}

async function getJson(url: string) {
  try {
    const res = await fetch(url);
    return (await res.json()).data ?? null;
  } catch {
    return null;
  }
}

async function getText(url: string) {
  try {
    const res = await fetch(url);
    return res.ok ? await res.text() : null;
  } catch {
    return null;
  }
}

export default async function globalSetup(config: FullConfig) {
  const api = process.env.VITE_API_BASE_URL ?? "http://127.0.0.1:5000";
  const frontend = config.projects[0]?.use?.baseURL ?? config.webServer?.url;
  const health = await getJson(`${api}/api/health`);
  const source = frontend ? await getText(`${frontend}/src/lib/config.ts`) : null;
  const problems = evaluateTargets(api, health, source);
  if (problems.length) {
    throw new Error(`E2E guard refused to run: ${problems.join("; ")}. Start the backend with RESTOCKER_PROFILE=demo, ` +
      "DEMO_MYSQL_DATABASE=restocker_test_demo_<x> and DEMO_MONGO_AUTH_DB_NAME=restocker_test_demo_<x>_auth, and set " +
      "VITE_API_BASE_URL to that backend.");
  }
  console.log(`E2E guard: backend ${api} uses ${health.database} / ${health.auth_database}; frontend ${frontend} targets the same backend`);
}
