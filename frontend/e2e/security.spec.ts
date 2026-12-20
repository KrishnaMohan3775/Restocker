import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

/**
 * Phase 7 browser security checks on a restocker_test_demo_* clone (guarded by global-setup):
 *  - stored XSS: payloads saved through the real API (staff flag note, NGO rejection reason) are
 *    rendered as inert text for every role that sees them; nothing executes, no element is created;
 *  - the auth token lives only in sessionStorage and is removed on logout.
 */
const API = process.env.VITE_API_BASE_URL ?? "http://127.0.0.1:5000";
const ACC = {
  manager: { email: "manager@restocker.demo", pw: process.env.DEMO_MANAGER_PASSWORD! },
  staff: { email: "staff@restocker.demo", pw: process.env.DEMO_STAFF_PASSWORD! },
  ngo: { email: "ngo@restocker.demo", pw: process.env.DEMO_NGO_PASSWORD! },
};
type Who = keyof typeof ACC;
const NOTE_XSS = `<img src=x onerror="window.__xss=1"><script>window.__xss=2</script>`;
const REASON_XSS = `<svg onload="window.__xss=3">reject</svg>`;

const tokens: Partial<Record<Who, string>> = {};
async function call(request: APIRequestContext, who: Who, path: string, method: "get" | "post" = "get", data?: object) {
  if (!tokens[who]) {
    const r = await request.post(`${API}/api/auth/login`, { data: { email: ACC[who].email, password: ACC[who].pw } });
    tokens[who] = (await r.json()).data.access_token;
  }
  const r = await request[method](`${API}${path}`, { headers: { Authorization: `Bearer ${tokens[who]}` }, data });
  return { status: r.status(), body: await r.json().catch(() => null) };
}
async function signIn(page: Page, who: Who) {
  await page.evaluate(() => sessionStorage.clear()).catch(() => undefined);
  await page.goto(`/login/${who}`);
  await page.getByLabel("Password", { exact: true }).fill(ACC[who].pw);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page).toHaveURL(`/${who}`);
}
async function assertInert(page: Page) {
  expect(await page.evaluate(() => (window as unknown as { __xss?: number }).__xss)).toBeUndefined();
  expect(await page.locator("main img[src='x'], main svg[onload], main script").count()).toBe(0);
}

test.describe.serial("browser security", () => {
  test.beforeEach(() => {
    test.skip(test.info().project.name !== "desktop", "state-changing tests run once (desktop project)");
  });
  const S: { batch?: number; flag?: number; donation?: number } = {};

  test("stored XSS in a staff flag note renders as text for staff and manager", async ({ page, request }) => {
    const d = new Date(); d.setDate(d.getDate() + 4);
    const expiry = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
    const b = await call(request, "staff", "/api/batches", "post", { product_id: 7, qty_received: 9, expiry_date: expiry, risk_score: 0.9 });
    S.batch = b.body.data.batch_id;
    const f = await call(request, "staff", `/api/batches/${S.batch}/flags`, "post", { reason: "OTHER", note: NOTE_XSS });
    expect(f.status).toBe(201);
    expect(f.body.data.note).toBe(NOTE_XSS);                                   // stored verbatim, escaped on output
    S.flag = f.body.data.flag_id;

    await signIn(page, "manager");
    await page.goto("/manager/donations");
    await expect(page.locator(`[data-testid=staff-flags-table] [data-row-key="${S.flag}"]`)).toContainText("<img src=x");
    await assertInert(page);
    await signIn(page, "staff");
    await page.goto("/staff/flags");
    await page.locator(`[data-testid=flags-table] [data-row-key="${S.flag}"]`).click();
    await expect(page.getByTestId("flag-detail")).toContainText("<script>window.__xss=2</script>");
    await assertInert(page);
  });

  test("stored XSS in an NGO rejection reason renders as text for NGO and manager", async ({ page, request }) => {
    const m = await call(request, "manager", `/api/batches/${S.batch}/match`, "post");
    expect(m.status).toBe(201);
    S.donation = m.body.data.donation.donation_id;
    expect((await call(request, "manager", `/api/donations/${S.donation}/approve`, "post")).status).toBe(200);
    expect((await call(request, "ngo", `/api/donations/${S.donation}/reject`, "post", { reason: REASON_XSS })).status).toBe(200);

    await signIn(page, "ngo");
    await page.goto("/ngo/history");
    await page.getByTestId("hist-REJECTED").click();
    await expect(page.locator(`[data-testid=history-table] [data-row-key="${S.donation}"]`)).toContainText("<svg onload");
    await assertInert(page);
    await signIn(page, "manager");
    await page.goto("/manager/donations");
    await page.getByTestId("tab-closed").click();
    await page.locator(`[data-testid=donations-table] [data-row-key="${S.donation}"]`).click();
    await expect(page.getByTestId("donation-timeline")).toBeVisible();
    await assertInert(page);
  });

  test("token is kept only in sessionStorage and removed on logout", async ({ page }) => {
    await signIn(page, "staff");
    const stored = await page.evaluate(() => ({
      session: Object.keys(sessionStorage).filter((k) => (sessionStorage.getItem(k) ?? "").includes("token")),
      local: Object.keys(localStorage).filter((k) => /token|session|auth/i.test(k) || (localStorage.getItem(k) ?? "").includes("token")),
      cookies: document.cookie,
    }));
    expect(stored.session.length).toBe(1);
    expect(stored.local).toEqual([]);
    expect(stored.cookies).toBe("");
    await page.getByRole("button", { name: /log out/i }).first().click();
    await expect(page).toHaveURL(/\/login\/staff/);
    expect(await page.evaluate(() => Object.keys(sessionStorage).filter((k) => (sessionStorage.getItem(k) ?? "").includes("token")))).toEqual([]);
  });
});
