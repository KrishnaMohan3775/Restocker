import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

/**
 * Staff mode (Phase 5.3) against the REAL backend in the demo profile, on a fresh demo clone with
 * the current-date scenarios seeded and the review-flag migration applied (see frontend/README.md).
 * Flag targets are chosen from live API data, so the spec does not depend on test order.
 * State-changing tests run once (desktop project); read-only checks run on desktop and mobile.
 */

const API = process.env.VITE_API_BASE_URL ?? "http://127.0.0.1:5000";
const SHOTS = process.env.SCREENSHOT_DIR;
const ACC = {
  manager: { email: "manager@restocker.demo", pw: process.env.DEMO_MANAGER_PASSWORD! },
  staff: { email: "staff@restocker.demo", pw: process.env.DEMO_STAFF_PASSWORD! },
  ngo: { email: "ngo@restocker.demo", pw: process.env.DEMO_NGO_PASSWORD! },
};
type Who = keyof typeof ACC;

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
async function api<T = any>(request: APIRequestContext, who: Who, path: string): Promise<T> {
  const r = await request.get(`${API}${path}`, { headers: { Authorization: `Bearer ${await token(request, who)}` } });
  expect(r.status(), path).toBe(200);
  return r.json();
}
const fmt = (n: number) => new Intl.NumberFormat("en-IN").format(n);
const rows = (page: Page, table: string) => page.locator(`[data-testid=${table}] tbody tr`);

test.describe("staff dashboard and inventory (read only)", () => {
  test("dashboard KPIs equal the API values; no horizontal overflow", async ({ page, request }) => {
    await signIn(page, "staff");
    const [prices, expiring, low, inv, open] = await Promise.all([
      api(request, "staff", "/api/prices"),
      api(request, "staff", "/api/reports/expiring-soon"),
      api(request, "staff", "/api/reports/low-stock"),
      api(request, "staff", "/api/reports/inventory-summary"),
      api(request, "staff", "/api/flags?status=OPEN"),
    ]);
    await expect(page.getByTestId("skpi-sellable-value")).toHaveText(fmt(prices.count));
    await expect(page.getByTestId("skpi-expiring-value")).toHaveText(fmt(expiring.count));
    await expect(page.getByTestId("skpi-lowstock-value")).toHaveText(fmt(low.count));
    await expect(page.getByTestId("skpi-available-value")).toHaveText(fmt(inv.summary.units_available));
    await expect(page.getByTestId("skpi-atrisk-value")).toHaveText(fmt(prices.data.filter((p: any) => p.risk_score >= 0.7).length));
    await expect(page.getByTestId("skpi-review-value")).toHaveText(fmt(open.count));
    await expect(rows(page, "sdash-expiring-table")).toHaveCount(expiring.count);
    await expect(page.getByTestId("activity-list")).toBeVisible();
    await shot(page, "s01-dashboard");
    await shot(page, "s01-dashboard-full", true);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
  });

  test("inventory: scope counts, search, category, sort, products view, staff batch detail", async ({ page, request }) => {
    const [active, lowS, expired, products] = await Promise.all([
      api(request, "staff", "/api/batches?status=ACTIVE"),
      api(request, "staff", "/api/batches?status=LOW_STOCK"),
      api(request, "staff", "/api/batches?status=EXPIRED&limit=1"),
      api(request, "staff", "/api/products"),
    ]);
    const inStock = [...active.data, ...lowS.data];
    await signIn(page, "staff");
    await page.goto("/staff/inventory");
    await expect(page.getByTestId("inv-count")).toHaveText(`${inStock.length} batches`);

    await page.getByTestId("inv-search").fill("milk");
    const milk = inStock.filter((b: any) => b.product_name.toLowerCase().includes("milk"));
    await expect(rows(page, "inv-batches-table")).toHaveCount(milk.length);
    await page.getByTestId("inv-search").fill("");

    const catOf = new Map(products.data.map((p: any) => [p.product_id, p.category_name]));
    await page.getByTestId("inv-category").selectOption({ label: "Dairy" });
    await expect(page.getByTestId("inv-count")).toHaveText(`${inStock.filter((b: any) => catOf.get(b.product_id) === "Dairy").length} batches`);
    await page.getByTestId("inv-category").selectOption("");

    await page.getByTestId("inv-sort").selectOption("risk_desc");
    const top = [...inStock].sort((a: any, b: any) => b.risk_score - a.risk_score || a.batch_id - b.batch_id)[0];
    await expect(rows(page, "inv-batches-table").first()).toHaveAttribute("data-row-key", String(top.batch_id));

    await page.getByTestId("inv-scope").selectOption("EXPIRED");
    await expect(page.getByTestId("inv-count")).toHaveText(`${fmt(expired.pagination.total)} batches`);
    await page.getByTestId("inv-scope").selectOption("in_stock");

    await page.getByRole("radio", { name: "Products" }).click();
    await expect(rows(page, "inv-products-table")).toHaveCount(products.count);
    await page.locator("[data-testid=inv-products-table] tbody tr", { hasText: "Milk 500ml" }).click();
    await expect(page.getByTestId("inv-product")).toHaveValue("1");
    await expect(page.getByTestId("inv-count")).toHaveText(`${inStock.filter((b: any) => b.product_id === 1).length} batches`);

    await rows(page, "inv-batches-table").first().click();
    const dlg = page.getByTestId("batch-detail");
    await expect(dlg).toBeVisible();
    await expect(dlg.getByText("Staff review flags")).toBeVisible();
    await expect(dlg.getByRole("heading", { name: "Donations" })).toHaveCount(0);       // manager-only data not requested
    await expect(dlg.getByText("Insufficient permissions")).toHaveCount(0);
    await shot(page, "s02-batch-detail");
  });

  test("at-risk: operational scores separated from synthetic ML predictions", async ({ page, request }) => {
    const prices = await api(request, "staff", "/api/prices");
    await signIn(page, "staff");
    await page.goto("/staff/at-risk");
    await expect(page.getByTestId("atrisk-count")).toHaveText(String(prices.data.filter((p: any) => p.risk_score >= 0.7).length));
    await page.getByRole("radio", { name: "≥ 0.40" }).click();
    await expect(page.getByTestId("atrisk-count")).toHaveText(String(prices.data.filter((p: any) => p.risk_score >= 0.4).length));
    await expect(page.getByTestId("atrisk-ml")).toContainText("Synthetic ML");
    await expect(page.getByTestId("atrisk-ml").getByRole("button", { name: "Flag" })).toHaveCount(0);   // no flagging from predictions
    await shot(page, "s03-at-risk");
  });
});

test.describe("access control", () => {
  test("other roles cannot use staff pages or staff actions", async ({ page, request }) => {
    for (const who of ["ngo", "manager"] as const) {
      await signIn(page, who);
      for (const path of ["/staff", "/staff/flags", "/staff/at-risk"]) {
        await page.goto(path);
        await expect(page).toHaveURL("/unauthorized");
      }
      await page.evaluate(() => sessionStorage.clear());
    }
    const anyBatch = (await api(request, "staff", "/api/prices")).data[0].batch_id;
    const post = async (who: Who, path: string, data?: object) =>
      (await request.post(`${API}${path}`, { headers: { Authorization: `Bearer ${await token(request, who)}` }, data })).status();
    expect(await post("manager", `/api/batches/${anyBatch}/flags`, { reason: "HIGH_RISK" })).toBe(403);
    expect(await post("ngo", `/api/batches/${anyBatch}/flags`, { reason: "HIGH_RISK" })).toBe(403);
    expect(await post("staff", "/api/flags/1/resolve")).toBe(403);
    expect((await request.get(`${API}/api/flags`, { headers: { Authorization: `Bearer ${await token(request, "ngo")}` } })).status()).toBe(403);
  });
});

// ------------------------------------------------------------------ flag workflow (desktop only, serial)
test.describe.serial("staff flag -> manager review", () => {
  test.beforeEach(() => {
    test.skip(test.info().project.name !== "desktop", "state-changing tests run once (desktop project)");
  });
  const S: { target?: any; second?: any; flagId?: number; secondFlagId?: number } = {};

  test("flag an at-risk batch; confirmation, persistence after reload", async ({ page, request }) => {
    const [prices, open] = await Promise.all([api(request, "staff", "/api/prices"), api(request, "staff", "/api/flags?status=OPEN")]);
    const flagged = new Set(open.data.map((f: any) => f.batch_id));
    const free = prices.data.filter((p: any) => !flagged.has(p.batch_id) && p.qty_available > 0);
    S.target = free.filter((p: any) => p.risk_score >= 0.7).sort((a: any, b: any) => b.risk_score - a.risk_score)[0];
    S.second = free.find((p: any) => p.batch_id !== S.target?.batch_id);
    expect(S.target, "no unflagged sellable batch with risk >= 0.70 — use a fresh seeded clone").toBeTruthy();

    await signIn(page, "staff");
    await page.goto("/staff/at-risk");
    await page.getByTestId(`flag-${S.target.batch_id}`).click();
    const dlg = page.getByTestId("flag-dialog");
    await expect(dlg).toBeVisible();
    await expect(page.getByTestId("submit-flag")).toBeDisabled();                       // no reason yet
    await page.getByTestId("reason-OTHER").check();
    await expect(page.getByTestId("submit-flag")).toBeDisabled();                       // OTHER needs a note
    await page.getByTestId("reason-HIGH_RISK").check();
    await page.getByTestId("flag-note").fill("Shelf is full; unlikely to sell before expiry");
    await shot(page, "s04-flag-dialog");
    await page.getByTestId("submit-flag").click();

    await expect(page.getByTestId("flag-notice")).toContainText(`Batch #${S.target.batch_id}`);
    await expect(page.getByTestId(`flagged-${S.target.batch_id}`)).toBeVisible();
    const stored = await api(request, "staff", `/api/flags?batch_id=${S.target.batch_id}&status=OPEN`);
    expect(stored.count).toBe(1);
    expect(stored.data[0]).toMatchObject({ reason: "HIGH_RISK", flagged_by: ACC.staff.email, note: "Shelf is full; unlikely to sell before expiry" });
    S.flagId = stored.data[0].flag_id;
    await expect(page.getByTestId("flag-notice")).toContainText(`flag #${S.flagId}`);

    await page.reload();                                                                // persisted server-side
    await expect(page.getByTestId(`flagged-${S.target.batch_id}`)).toHaveText(`Flagged #${S.flagId}`);
    await page.goto("/staff/flags");
    await expect(page.locator(`[data-testid=flags-table] [data-row-key="${S.flagId}"]`)).toContainText("Awaiting manager");
    await shot(page, "s05-flags-open");
  });

  test("duplicate submission is refused by the backend and explained", async ({ page, request }) => {
    expect(S.second, "need a second sellable batch").toBeTruthy();
    await signIn(page, "staff");
    await page.goto("/staff/inventory");
    await page.getByTestId("inv-search").fill(String(S.second.batch_id));
    await page.getByTestId(`flag-${S.second.batch_id}`).click();
    await page.getByTestId("reason-SLOW_MOVING").check();
    // Someone else flags the same batch first (another session).
    const r = await request.post(`${API}/api/batches/${S.second.batch_id}/flags`, {
      headers: { Authorization: `Bearer ${await token(request, "staff")}` }, data: { reason: "OVERSTOCK" },
    });
    expect(r.status()).toBe(201);
    S.secondFlagId = (await r.json()).data.flag_id;
    await page.getByTestId("submit-flag").click();
    await expect(page.getByTestId("flag-error")).toContainText("already has an open review flag");
    expect((await api(request, "staff", `/api/flags?batch_id=${S.second.batch_id}`)).count).toBe(1);
    await page.keyboard.press("Escape");
    await page.reload();
    await page.getByTestId("inv-search").fill(String(S.second.batch_id));
    await expect(page.getByTestId(`flagged-${S.second.batch_id}`)).toBeVisible();
  });

  test("manager sees the flags, acts, and resolves; staff sees the outcome", async ({ page, request }) => {
    await signIn(page, "manager");
    await page.goto("/manager/donations");
    const panel = page.getByTestId("staff-flags");
    await expect(panel.locator(`[data-row-key="${S.flagId}"]`)).toContainText(String(S.target.batch_id));
    await expect(panel.locator(`[data-row-key="${S.secondFlagId}"]`)).toBeVisible();
    const openBefore = (await api(request, "manager", "/api/flags?status=OPEN")).count;
    await expect(page.getByTestId("staff-flags-count")).toHaveText(String(openBefore));
    await shot(page, "s06-manager-flags");

    // The manager acts through the existing procedure (matching), then closes the flag.
    await page.getByTestId("run-matching").click();
    await page.getByTestId("confirm-action").click();
    await expect(page.getByTestId("donation-notice")).toBeVisible();
    await page.getByTestId(`resolve-${S.flagId}`).click();
    await page.getByTestId("resolve-note").fill("Reviewed: sent to donation matching");
    await page.getByTestId("confirm-resolve").click();
    await expect(page.getByTestId("staff-flags-notice")).toContainText(`Flag #${S.flagId}`);
    await expect(page.getByTestId("staff-flags-count")).toHaveText(String(openBefore - 1));
    const resolved = (await api(request, "manager", `/api/flags/${S.flagId}`)).data;
    expect(resolved).toMatchObject({ status: "RESOLVED", resolved_by: ACC.manager.email, resolution_note: "Reviewed: sent to donation matching" });
    await page.evaluate(() => sessionStorage.clear());

    await signIn(page, "staff");
    await page.goto("/staff/flags");
    await page.getByRole("radio", { name: "Resolved" }).click();
    const row = page.locator(`[data-testid=flags-table] [data-row-key="${S.flagId}"]`);
    await expect(row).toContainText("Resolved");
    if (resolved.latest_donation_status) await expect(row).toContainText(`Donation #${resolved.latest_donation_id}`);
    await row.click();
    await expect(page.getByTestId("flag-detail")).toContainText("Reviewed: sent to donation matching");
    // Staff see the role label, never the manager's e-mail (Phase 5.5 decision).
    await expect(page.getByTestId("flag-detail")).toContainText("Manager");
    await expect(page.getByTestId("flag-detail")).not.toContainText(ACC.manager.email);
    await shot(page, "s07-flag-resolved");
    await page.keyboard.press("Escape");

    await page.goto("/staff/activity");
    const list = page.getByTestId("activity-list");
    await expect(list.locator("li[data-kind=flag]", { hasText: `Batch #${S.target.batch_id} flagged` })).toContainText(ACC.staff.email);
    await expect(list.locator("li[data-kind=resolved]", { hasText: `Flag #${S.flagId} resolved` })).toContainText("Manager");
    await expect(list).not.toContainText(ACC.manager.email);
    await shot(page, "s08-activity");
  });
});

test.describe("themes", () => {
  test("dark theme: staff dashboard and inventory", async ({ page }) => {
    await page.emulateMedia({ colorScheme: "dark" });
    await signIn(page, "staff");
    await expect(page.locator("html")).toHaveClass(/dark/);
    await page.waitForTimeout(500);
    await shot(page, "s09-dashboard-dark");
    await page.goto("/staff/inventory");
    await expect(rows(page, "inv-batches-table").first()).toBeVisible();
    await shot(page, "s10-inventory-dark");
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
  });
});
