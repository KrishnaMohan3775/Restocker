import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

/**
 * NGO mode (Phase 5.4) against the REAL backend in the demo profile, on a fresh demo clone
 * (scenarios seeded, review-flag table applied, demo accounts). Never against restocker_demo.
 *
 * The serial workflow creates its own offers through the existing API on the clone:
 * staff receives new high-risk Bakery batches (POST /api/batches), the manager runs matching and
 * approves (sp_match_donations / sp_approve_donation), then the NGO acts in the UI.
 * Read-only checks run on desktop and mobile; state-changing tests run once (desktop).
 */

const API = process.env.VITE_API_BASE_URL ?? "http://127.0.0.1:5000";
const SHOTS = process.env.SCREENSHOT_DIR;
const ACC = {
  manager: { email: "manager@restocker.demo", pw: process.env.DEMO_MANAGER_PASSWORD! },
  staff: { email: "staff@restocker.demo", pw: process.env.DEMO_STAFF_PASSWORD! },
  ngo: { email: "ngo@restocker.demo", pw: process.env.DEMO_NGO_PASSWORD! },
};
type Who = keyof typeof ACC;
const NGO_ID = 6;

async function shot(page: Page, name: string, full = false) {
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/${test.info().project.name}-${name}.png`, fullPage: full });
}
async function signIn(page: Page, who: Who) {
  await page.goto(`/login/${who}`);
  await page.getByLabel("Password", { exact: true }).fill(ACC[who].pw);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page).toHaveURL(`/${who}`);
}
const tokens: Partial<Record<Who, string>> = {};
async function token(request: APIRequestContext, who: Who) {
  if (!tokens[who]) {
    const r = await request.post(`${API}/api/auth/login`, { data: { email: ACC[who].email, password: ACC[who].pw } });
    expect(r.status()).toBe(200);
    tokens[who] = (await r.json()).data.access_token;
  }
  return tokens[who]!;
}
async function call(request: APIRequestContext, who: Who, method: "get" | "post", path: string, data?: object) {
  const r = await request[method](`${API}${path}`, { headers: { Authorization: `Bearer ${await token(request, who)}` }, data });
  return { status: r.status(), body: await r.json().catch(() => null) };
}
async function api<T = any>(request: APIRequestContext, who: Who, path: string): Promise<T> {
  const r = await call(request, who, "get", path);
  expect(r.status, path).toBe(200);
  return r.body;
}
const fmt = (n: number) => new Intl.NumberFormat("en-IN").format(n);
const rows = (page: Page, table: string) => page.locator(`[data-testid=${table}] tbody tr`);

test.describe("NGO dashboard (read only)", () => {
  test("KPIs come from the NGO's own donations; identity from the backend", async ({ page, request }) => {
    const mine = (await api(request, "ngo", "/api/donations")).data as any[];
    expect(mine.every((d) => d.ngo_id === NGO_ID && d.offered_at)).toBe(true);           // backend scoping
    const n = (s: string) => mine.filter((d) => d.status === s).length;
    const picked = mine.filter((d) => d.status === "PICKED_UP");
    await signIn(page, "ngo");
    await expect(page.getByTestId("ngo-identity")).toContainText(`NGO #${NGO_ID}`);
    await expect(page.getByTestId("nkpi-pending-value")).toHaveText(fmt(n("OFFERED")));
    await expect(page.getByTestId("nkpi-available-value")).toHaveText(fmt(mine.filter((d) => d.status === "OFFERED" && d.days_to_pickup_deadline >= 0).length));
    await expect(page.getByTestId("nkpi-accepted-value")).toHaveText(fmt(n("ACCEPTED")));
    await expect(page.getByTestId("nkpi-completed-value")).toHaveText(fmt(picked.length));
    await expect(page.getByTestId("nkpi-rejected-value")).toHaveText(fmt(n("REJECTED")));
    await expect(page.getByTestId("nkpi-received-value")).toHaveText(fmt(picked.reduce((t, d) => t + d.picked_up_qty, 0)));
    await shot(page, "n01-dashboard", true);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
  });

  test("history: per-status counts and filters match the API", async ({ page, request }) => {
    const mine = (await api(request, "ngo", "/api/donations")).data as any[];
    await signIn(page, "ngo");
    await page.goto("/ngo/history");
    await expect(page.getByTestId("hist-count-ALL")).toHaveText(String(mine.length));
    for (const s of ["PICKED_UP", "REJECTED", "CANCELLED", "EXPIRED"]) {
      await expect(page.getByTestId(`hist-count-${s}`)).toHaveText(String(mine.filter((d) => d.status === s).length));
    }
    await page.getByTestId("hist-PICKED_UP").click();
    await expect(rows(page, "history-table")).toHaveCount(mine.filter((d) => d.status === "PICKED_UP").length);
    await shot(page, "n02-history");
  });

  test("backend failure and loading states", async ({ page }) => {
    await signIn(page, "ngo");
    // Failure: the donations request fails once; the page reports it and recovers on retry.
    let fail = true;
    await page.route("**/api/donations", (route) => (fail ? route.fulfill({ status: 503, contentType: "application/json", body: JSON.stringify({ error: { status: 503, message: "Database is unavailable; please retry" } }) }) : route.continue()));
    await page.goto("/ngo/offers");
    await expect(page.getByText("Database is unavailable; please retry")).toBeVisible();
    fail = false;
    await page.getByRole("button", { name: /retry/i }).click();
    await expect(page.getByText("Database is unavailable; please retry")).toHaveCount(0);
    await page.unroute("**/api/donations");
    // Loading: a slow (real) response shows the loading state first.
    await page.route("**/api/donations", async (route) => { await new Promise((r) => setTimeout(r, 1200)); await route.continue(); });
    await page.goto("/ngo/history");
    await expect(page.getByRole("status").filter({ hasText: "Loading" }).first()).toBeVisible();
    await expect(page.getByTestId("hist-count-ALL")).not.toHaveText("…");
    await page.unroute("**/api/donations");
  });
});

test.describe("NGO access control", () => {
  test("role guards in the UI and ownership on the backend", async ({ page, request }) => {
    await signIn(page, "ngo");
    for (const path of ["/manager", "/manager/donations", "/staff", "/staff/flags"]) {
      await page.goto(path);
      await expect(page).toHaveURL("/unauthorized");
    }
    await page.evaluate(() => sessionStorage.clear());
    for (const who of ["manager", "staff"] as const) {
      await signIn(page, who);
      await page.goto("/ngo/offers");
      await expect(page).toHaveURL("/unauthorized");
      await page.evaluate(() => sessionStorage.clear());
    }
    // Another NGO's offered donation: invisible and not actionable for NGO 6, whatever the id.
    const others = (await api(request, "manager", "/api/donations")).data.filter((d: any) => d.ngo_id !== NGO_ID && d.offered_at);
    expect(others.length, "synthetic history has offers to other NGOs").toBeGreaterThan(0);
    const foreign = others[0].donation_id;
    expect((await call(request, "ngo", "get", `/api/donations/${foreign}`)).status).toBe(404);
    expect((await call(request, "ngo", "post", `/api/donations/${foreign}/accept`)).status).toBe(404);
    expect((await call(request, "ngo", "post", `/api/donations/${foreign}/reject`)).status).toBe(404);
    expect((await call(request, "ngo", "get", `/api/donations?ngo_id=${others[0].ngo_id}`)).status).toBe(403);
    expect((await call(request, "ngo", "get", `/api/ngos/${others[0].ngo_id}`)).status).toBe(404);
    for (const path of ["/api/donations/match", `/api/donations/${foreign}/approve`, `/api/donations/${foreign}/cancel`, `/api/donations/${foreign}/pickup`]) {
      expect((await call(request, "ngo", "post", path, { picked_up_qty: 1 })).status, path).toBe(403);
    }
  });
});

// ------------------------------------------------------------------ lifecycle (desktop only, serial)
test.describe.serial("NGO offer lifecycle", () => {
  test.beforeEach(() => {
    test.skip(test.info().project.name !== "desktop", "state-changing tests run once (desktop project)");
  });
  const S: { offers: any[]; batches: number[] } = { offers: [], batches: [] };
  const batch = async (request: APIRequestContext, id: number) => (await api(request, "manager", `/api/batches/${id}`)).data;

  test("empty state, then offers created by the real matching and approval", async ({ page, request }) => {
    await signIn(page, "ngo");
    const open = (await api(request, "ngo", "/api/donations?status=OFFERED")).count;
    await page.goto("/ngo/offers");
    if (open === 0) await expect(page.getByText("No open offers right now")).toBeVisible();

    // Staff receive three high-risk Bakery batches expiring in 4 days (existing endpoint).
    const exp = new Date();
    exp.setDate(exp.getDate() + 4);
    const expiry = `${exp.getFullYear()}-${String(exp.getMonth() + 1).padStart(2, "0")}-${String(exp.getDate()).padStart(2, "0")}`;
    for (let i = 0; i < 3; i++) {
      const r = await call(request, "staff", "post", "/api/batches", { product_id: 7, qty_received: 10 + i, expiry_date: expiry, risk_score: 0.85 });
      expect(r.status).toBe(201);
      S.batches.push(r.body.data.batch_id);
    }
    expect((await call(request, "manager", "post", "/api/donations/match")).status).toBe(200);
    for (const b of S.batches) {
      const pend = (await api(request, "manager", `/api/donations?status=PENDING_APPROVAL&batch_id=${b}`)).data;
      expect(pend.length, `matching created a recommendation for batch ${b}`).toBe(1);
      expect(pend[0].ngo_id, "Bakery recommendations go to NGO 6").toBe(NGO_ID);
      expect((await call(request, "manager", "post", `/api/donations/${pend[0].donation_id}/approve`)).status).toBe(200);
      S.offers.push(pend[0]);
    }

    await page.reload();
    for (const d of S.offers) {
      const card = page.getByTestId(`offer-${d.donation_id}`);
      await expect(card).toContainText("Rusk 200g");
      await expect(card).toContainText("Bakery");
      await expect(card).toContainText(`${d.qty} units`);
      await expect(card).toContainText("Offered");
    }
    await page.getByTestId(`details-${S.offers[0].donation_id}`).click();
    const dlg = page.getByTestId("ngo-donation-detail");
    await expect(dlg).toContainText(`#${S.offers[0].batch_id}`);
    await expect(dlg.getByTestId("ngo-timeline")).toContainText("Offered by the store");
    await shot(page, "n03-offer-detail");
    await dlg.getByRole("button", { name: "Close" }).click();
    await shot(page, "n04-offers");
  });

  test("accept: confirmed, persisted, and NO inventory change", async ({ page, request }) => {
    const d = S.offers[0];
    const before = await batch(request, d.batch_id);
    await signIn(page, "ngo");
    await page.goto("/ngo/offers");
    await page.getByTestId(`accept-${d.donation_id}`).click();
    await expect(page.getByRole("dialog").getByText(`Accept donation #${d.donation_id}?`)).toBeVisible();
    await page.getByTestId("confirm-action").click();
    await expect(page.getByTestId("ngo-notice")).toContainText(`Donation #${d.donation_id} accepted`);
    await expect(page.getByTestId(`offer-${d.donation_id}`)).toHaveCount(0);
    expect((await api(request, "ngo", `/api/donations/${d.donation_id}`)).data.status).toBe("ACCEPTED");
    const after = await batch(request, d.batch_id);
    expect([after.qty_remaining, after.qty_reserved]).toEqual([before.qty_remaining, before.qty_reserved]);
    expect(after.qty_reserved).toBe(d.qty);                                               // still reserved for the NGO
    await page.goto("/ngo/pickups");
    await expect(page.locator(`[data-testid=pickups-accepted-table] [data-row-key="${d.donation_id}"]`)).toBeVisible();
    await shot(page, "n05-pickups");
    // Not actionable any more.
    expect((await call(request, "ngo", "post", `/api/donations/${d.donation_id}/accept`)).status).toBe(409);
    expect((await call(request, "ngo", "post", `/api/donations/${d.donation_id}/reject`)).status).toBe(409);
  });

  test("reject with reason: persisted, reservation released, shown in history", async ({ page, request }) => {
    const d = S.offers[1];
    const before = await batch(request, d.batch_id);
    await signIn(page, "ngo");
    await page.goto("/ngo/offers");
    await page.getByTestId(`reject-${d.donation_id}`).click();
    await page.getByTestId("reject-reason").fill("No storage space this week");
    await shot(page, "n06-reject-dialog");
    await page.getByTestId("confirm-reject").click();
    await expect(page.getByTestId("ngo-notice")).toContainText(`Donation #${d.donation_id} rejected`);
    const stored = (await api(request, "ngo", `/api/donations/${d.donation_id}`)).data;
    expect([stored.status, stored.rejection_reason]).toEqual(["REJECTED", "No storage space this week"]);
    const after = await batch(request, d.batch_id);
    expect([after.qty_remaining, after.qty_reserved]).toEqual([before.qty_remaining, before.qty_reserved - d.qty]);
    expect((await call(request, "ngo", "post", `/api/donations/${d.donation_id}/accept`)).status).toBe(409);
    await page.goto("/ngo/history");
    await page.getByTestId("hist-REJECTED").click();
    await expect(page.locator(`[data-testid=history-table] [data-row-key="${d.donation_id}"]`)).toContainText("No storage space this week");
  });

  test("offer withdrawn while on screen: the backend refusal is shown and the list refreshes", async ({ page, request }) => {
    const d = S.offers[2];
    await signIn(page, "ngo");
    await page.goto("/ngo/offers");
    await expect(page.getByTestId(`offer-${d.donation_id}`)).toBeVisible();
    expect((await call(request, "manager", "post", `/api/donations/${d.donation_id}/cancel`)).status).toBe(200);
    await page.getByTestId(`accept-${d.donation_id}`).click();
    await page.getByTestId("confirm-action").click();
    await expect(page.getByTestId("ngo-notice")).toContainText("Only offered donations can be accepted");
    await expect(page.getByTestId(`offer-${d.donation_id}`)).toHaveCount(0);
    expect((await api(request, "ngo", `/api/donations/${d.donation_id}`)).data.status).toBe("CANCELLED");
  });

  test("pickup completion (manager, existing lifecycle) is the only stock deduction; impact updates", async ({ page, request }) => {
    const d = S.offers[0];
    const unitsBefore = (await api(request, "ngo", "/api/donations?status=PICKED_UP")).data.reduce((t: number, x: any) => t + x.picked_up_qty, 0);
    const before = await batch(request, d.batch_id);
    expect((await call(request, "manager", "post", `/api/donations/${d.donation_id}/pickup`, { picked_up_qty: d.qty })).status).toBe(200);
    const after = await batch(request, d.batch_id);
    expect([after.qty_remaining, after.qty_reserved]).toEqual([before.qty_remaining - d.qty, before.qty_reserved - d.qty]);

    await signIn(page, "ngo");
    await page.goto("/ngo/pickups");
    await expect(page.locator(`[data-testid=pickups-done-table] [data-row-key="${d.donation_id}"]`)).toContainText(`${d.qty} units`);
    await page.locator(`[data-testid=pickups-done-table] [data-row-key="${d.donation_id}"]`).click();
    await expect(page.getByTestId("ngo-timeline")).toContainText("Pickup completed");
    await expect(page.getByTestId("ngo-timeline")).toContainText("Accepted by you");
    await page.keyboard.press("Escape");
    await page.goto("/ngo/impact");
    await expect(page.getByTestId("imp-units-value")).toHaveText(fmt(unitsBefore + d.qty));
    await expect(page.getByTestId("impact-accepted-note")).toContainText("awaiting pickup");
    await page.waitForTimeout(500);
    await shot(page, "n07-impact");
  });
});

test.describe("NGO themes", () => {
  test("dark theme: dashboard and offers", async ({ page }) => {
    await page.emulateMedia({ colorScheme: "dark" });
    await signIn(page, "ngo");
    await expect(page.locator("html")).toHaveClass(/dark/);
    await expect(page.getByTestId("ngo-identity")).toContainText("NGO #6");
    await shot(page, "n08-dashboard-dark");
    await page.goto("/ngo/history");
    await expect(page.getByTestId("hist-count-ALL")).not.toHaveText("…");
    await shot(page, "n09-history-dark");
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
  });
});
