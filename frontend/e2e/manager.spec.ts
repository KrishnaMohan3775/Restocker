import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

/**
 * Manager dashboard and modules against the REAL backend (demo profile).
 * State-changing tests (markdowns, matching, approval, rejection, pickup) must run on a FRESH demo
 * clone with the current-date scenarios seeded (see frontend/README.md); they run once, serially, in
 * the desktop project. The mobile project runs only read-only checks.
 */

const API = process.env.VITE_API_BASE_URL ?? "http://127.0.0.1:5000";
const SHOTS = process.env.SCREENSHOT_DIR;
const PW = {
  manager: process.env.DEMO_MANAGER_PASSWORD!,
  staff: process.env.DEMO_STAFF_PASSWORD!,
  ngo: process.env.DEMO_NGO_PASSWORD!,
};

async function shot(page: Page, name: string, full = false) {
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/${test.info().project.name}-${name}.png`, fullPage: full });
}

async function signInManager(page: Page) {
  await page.goto("/login/manager");
  await page.getByLabel("Password", { exact: true }).fill(PW.manager);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page).toHaveURL("/manager");
}

async function apiToken(request: APIRequestContext, email: string, password: string) {
  const r = await request.post(`${API}/api/auth/login`, { data: { email, password } });
  expect(r.status()).toBe(200);
  return (await r.json()).data.access_token as string;
}

async function api<T = any>(request: APIRequestContext, token: string, path: string): Promise<T> {
  const r = await request.get(`${API}${path}`, { headers: { Authorization: `Bearer ${token}` } });
  expect(r.status(), path).toBe(200);
  return r.json();
}

let mgrToken = "";
test.beforeAll(async ({ request }) => {
  mgrToken = await apiToken(request, "manager@restocker.demo", PW.manager);
});

test.describe("dashboard", () => {
  test("KPIs show the backend's values", async ({ page, request }) => {
    await signInManager(page);
    const [products, inv, expiring, low, rep] = await Promise.all([
      api(request, mgrToken, "/api/products"),
      api(request, mgrToken, "/api/reports/inventory-summary"),
      api(request, mgrToken, "/api/reports/expiring-soon"),
      api(request, mgrToken, "/api/reports/low-stock"),
      api(request, mgrToken, "/api/reports/donations"),
    ]);
    const fmt = (n: number) => new Intl.NumberFormat("en-IN").format(n);
    await expect(page.getByTestId("kpi-products-value")).toHaveText(fmt(products.count));
    await expect(page.getByTestId("kpi-available-value")).toHaveText(fmt(inv.summary.units_available));
    await expect(page.getByTestId("kpi-expiring-value")).toHaveText(fmt(expiring.count));
    await expect(page.getByTestId("kpi-lowstock-value")).toHaveText(fmt(low.count));
    const pending = rep.data.by_status.find((r: { status: string }) => r.status === "PENDING_APPROVAL")?.donations ?? 0;
    await expect(page.getByTestId("kpi-pending-value")).toHaveText(fmt(pending));
    await expect(page.getByTestId("dash-forecast")).toContainText("Synthetic ML");
    await expect(page.getByTestId("dash-mlrisk")).toContainText("Synthetic ML");
    await page.waitForTimeout(600);
    await shot(page, "m01-dashboard");
    await shot(page, "m01-dashboard-full", true);
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow).toBeLessThanOrEqual(0);
  });
});

test.describe("inventory", () => {
  test("batches: filters and paging match the API; detail dialog", async ({ page, request }) => {
    await signInManager(page);
    await page.goto("/manager/inventory");
    const active = await api(request, mgrToken, "/api/batches?status=ACTIVE&limit=1");
    await expect(page.getByTestId("batches-total")).toHaveText(`${active.pagination.total} batches`);
    await page.getByTestId("filter-expiry").selectOption("2");
    const within2 = await api(request, mgrToken, "/api/batches?status=ACTIVE&expiring_within_days=2&limit=25");
    await expect(page.getByTestId("batches-total")).toHaveText(`${within2.pagination.total} batches`);
    for (const b of within2.data) await expect(page.locator(`[data-row-key="${b.batch_id}"]`)).toBeVisible();
    await page.getByTestId("filter-expiry").selectOption("");
    await page.getByTestId("filter-product").selectOption({ label: "Milk 500ml" });
    const milk = await api(request, mgrToken, "/api/batches?status=ACTIVE&product_id=1&limit=1");
    await expect(page.getByTestId("batches-total")).toHaveText(`${milk.pagination.total} batches`);
    await page.locator("[data-testid=batches-table] tbody tr").first().click();
    await expect(page.getByTestId("batch-detail")).toBeVisible();
    await expect(page.getByTestId("batch-ml")).toContainText("Synthetic ML");
    await shot(page, "m02-batch-detail");
    await page.getByRole("button", { name: "Close" }).click();
  });

  test("products search, expiring and low-stock views", async ({ page, request }) => {
    await signInManager(page);
    await page.goto("/manager/inventory");
    await page.getByRole("radio", { name: "Products" }).click();
    await page.getByTestId("product-search").fill("milk");
    await expect(page.locator("[data-testid=products-table] tbody tr")).toHaveCount(1);
    await page.getByRole("radio", { name: "Expiring soon" }).click();
    const exp = await api(request, mgrToken, "/api/reports/expiring-soon");
    await expect(page.locator("[data-testid=expiring-table] tbody tr")).toHaveCount(exp.count);
    await page.getByRole("radio", { name: "Low stock" }).click();
    const low = await api(request, mgrToken, "/api/reports/low-stock");
    await expect(page.locator("[data-testid=lowstock-table] tbody tr")).toHaveCount(low.count);
  });
});

test.describe("forecasts and risk", () => {
  test("forecasts are labelled synthetic and match the API", async ({ page, request }) => {
    await signInManager(page);
    await page.goto("/manager/forecasts");
    await expect(page.getByText("Synthetic ML output.")).toBeVisible();
    await expect(page.locator("[data-testid=forecast-table] tbody tr")).toHaveCount(30);
    await page.getByTestId("forecast-product").selectOption({ label: "Curd 500g" });
    const fc = await api(request, mgrToken, "/api/forecasts/demand?product_id=2");
    await expect(page.locator("[data-testid=forecast-values] tbody tr")).toHaveCount(fc.count);
    const first = fc.data[0];
    await expect(page.locator("[data-testid=forecast-values] tbody tr").first()).toContainText(
      new Intl.NumberFormat("en-IN", { maximumFractionDigits: 2 }).format(first.predicted_demand),
    );
    await page.getByRole("radio", { name: "Compare with baseline" }).click();
    await expect(page.locator("[data-testid=forecast-values] tbody tr")).toHaveCount(fc.count * 2);
    await shot(page, "m03-forecasts");
  });

  test("risk: current v1.0.1 predictions vs historical evaluation, operational values separate", async ({ page, request }) => {
    await signInManager(page);
    await page.goto("/manager/risk");
    const cur = await api(request, mgrToken, "/api/risk/batches");
    await expect(page.locator("[data-testid=risk-table] tbody tr")).toHaveCount(cur.count);
    await expect(page.getByTestId("risk-table-section")).toContainText("hgb-unsold-risk-1.0.1");
    await expect(page.getByRole("columnheader", { name: /Operational status/ })).toBeVisible();
    await shot(page, "m04-risk");
    await page.getByRole("radio", { name: "Historical evaluation" }).click();
    const ev = await api(request, mgrToken, "/api/risk/batches?set=evaluation");
    await expect(page.locator("[data-testid=risk-table] tbody tr")).toHaveCount(ev.count);
    await expect(page.getByRole("columnheader", { name: /Operational status/ })).toHaveCount(0);
  });
});

test.describe("NGO network and analytics", () => {
  test("map markers come from stored coordinates; filters work", async ({ page, request }) => {
    await signInManager(page);
    await page.goto("/manager/ngos");
    const m = await api(request, mgrToken, "/api/ngos/map");
    await expect(page.locator("[data-testid=ngo-map] path.leaflet-interactive")).toHaveCount(m.count);
    await expect(page.locator("[data-testid=ngo-table] tbody tr")).toHaveCount((await api(request, mgrToken, "/api/ngos")).count);
    await page.getByTestId("ngo-verified").selectOption("false");
    const unv = await api(request, mgrToken, "/api/ngos?verified=false");
    await expect(page.locator("[data-testid=ngo-table] tbody tr")).toHaveCount(unv.count);
    await page.getByTestId("ngo-verified").selectOption("");
    await page.getByTestId("ngo-category").selectOption("Bakery");
    const bakery = await api(request, mgrToken, "/api/ngos?category=Bakery");
    await expect(page.locator("[data-testid=ngo-table] tbody tr")).toHaveCount(bakery.count);
    await page.waitForTimeout(800);
    await shot(page, "m05-ngo-network");
    await page.locator("[data-testid=ngo-table] tbody tr").first().click();
    await expect(page.getByTestId("ngo-detail")).toContainText("Capacity by pickup date");
  });

  test("analytics charts render from report endpoints", async ({ page, request }) => {
    await signInManager(page);
    await page.goto("/manager/analytics");
    const waste = await api(request, mgrToken, "/api/reports/waste");
    await expect(page.getByTestId("an-waste-value")).toHaveText(new Intl.NumberFormat("en-IN").format(waste.summary.total_wasted_quantity));
    for (const id of ["an-sales-trend", "an-sales-category", "an-inventory"]) {
      await expect(page.getByTestId(id).locator("svg.recharts-surface").first()).toBeVisible();
    }
    await page.waitForTimeout(600);
    await shot(page, "m06-analytics");
  });
});

test.describe("access control", () => {
  test("staff and NGO cannot open manager modules; backend refuses manager actions", async ({ page, request }) => {
    for (const [slug, pw] of [["staff", PW.staff], ["ngo", PW.ngo]] as const) {
      await page.goto(`/login/${slug}`);
      await page.getByLabel("Password", { exact: true }).fill(pw);
      await page.getByRole("button", { name: "Log in" }).click();
      await expect(page).toHaveURL(`/${slug}`);
      for (const path of ["/manager/donations", "/manager/markdowns", "/manager/inventory"]) {
        await page.goto(path);
        await expect(page).toHaveURL("/unauthorized");
      }
      const t = await page.evaluate(() => JSON.parse(sessionStorage.getItem("restocker-session")!).token as string);
      const r = await request.post(`${API}/api/markdowns/run`, { headers: { Authorization: `Bearer ${t}` } });
      expect(r.status()).toBe(403);
      await page.evaluate(() => sessionStorage.clear());
    }
  });
});

// ------------------------------------------------------------------ state-changing workflow (desktop only, serial)
test.describe.serial("manager workflow on the demo clone", () => {
  test.beforeEach(() => {
    test.skip(test.info().project.name !== "desktop", "state-changing tests run once (desktop project)");
  });

  const ids: { milk?: number; bread?: number; accept?: number; reject?: number; acceptedDonation?: number } = {};

  test.beforeAll(async ({ request }) => {
    test.skip(test.info().project.name !== "desktop", "state-changing tests run once (desktop project)");
    const exp = await api(request, mgrToken, "/api/reports/expiring-soon");
    const find = (name: string, days: number) => exp.data.find((r: any) => r.product_name === name && r.days_to_expiry === days)?.batch_id;
    ids.milk = find("Milk 500ml", 1);
    ids.bread = find("Bread 400g", 2);
    ids.accept = find("Rusk 200g", 4);
    ids.reject = find("Burger Buns 4pcs", 4);
    expect([ids.milk, ids.bread, ids.accept, ids.reject].every(Boolean), `scenario batches not found — seed the clone (${JSON.stringify(ids)})`).toBe(true);
  });

  test("markdown run re-prices near-expiry stock through the procedure", async ({ page, request }) => {
    await signInManager(page);
    await page.goto("/manager/markdowns");
    await expect(page.locator("[data-testid=md-discounted-table] tbody tr")).toHaveCount(0);
    await page.getByTestId("run-markdowns").click();
    await page.getByTestId("confirm-action").click();
    await expect(page.getByTestId("markdown-result")).toContainText("re-priced by the database rules");
    for (const id of [ids.milk!, ids.bread!]) await expect(page.locator(`[data-testid=md-discounted-table] [data-row-key="${id}"]`)).toBeVisible();
    const milk = (await api(request, mgrToken, `/api/batches/${ids.milk}`)).data;
    const bread = (await api(request, mgrToken, `/api/batches/${ids.bread}`)).data;
    expect(milk.current_price).toBeCloseTo(Math.round(milk.original_price * 50) / 100, 2);
    expect(bread.current_price).toBeCloseTo(Math.round(bread.original_price * 65) / 100, 2);
    await expect(page.locator(`[data-testid=md-changes-table] tbody tr`).first()).toBeVisible();
    await shot(page, "m07-markdowns");
  });

  test("matching, review with reasons, approve (reserves) and reject (releases)", async ({ page, request }) => {
    await signInManager(page);
    await page.goto("/manager/donations");
    await page.getByTestId("run-matching").click();
    await page.getByTestId("confirm-action").click();
    await expect(page.getByTestId("donation-notice")).toContainText("recommendation");
    const pend = await api(request, mgrToken, "/api/donations?status=PENDING_APPROVAL");
    const accept = pend.data.find((d: any) => d.batch_id === ids.accept);
    const reject = pend.data.find((d: any) => d.batch_id === ids.reject);
    expect(accept && reject).toBeTruthy();
    await expect(page.getByTestId("count-pending")).toHaveText(String(pend.count));

    await page.getByTestId(`review-${accept.donation_id}`).click();
    const reasons = page.getByTestId("match-reasons");
    await expect(reasons).toContainText("days to expiry");
    // Phase 6: batch rules are the server's verdicts (v_donation_batch_eligibility), not React checks.
    await expect(reasons.locator("[data-rule=risk_ok]")).toHaveAttribute("data-passed", "true");
    await expect(reasons).toContainText("at least 0.70");
    await expect(reasons).toContainText("50%");
    await shot(page, "m08-review");
    await page.getByTestId("approve-recommendation").click();
    await expect(page.getByTestId("donation-notice")).toContainText("approved");
    const b1 = (await api(request, mgrToken, `/api/batches/${ids.accept}`)).data;
    expect(b1.qty_reserved).toBe(accept.qty);                                   // stock reserved on approval
    await page.getByTestId("tab-offered").click();
    await expect(page.locator(`[data-testid=donations-table] [data-row-key="${accept.donation_id}"]`)).toBeVisible();

    await page.getByTestId("tab-pending").click();
    await page.getByTestId(`review-${reject.donation_id}`).click();
    await page.getByTestId("reject-recommendation").click();
    await expect(page.getByTestId("donation-notice")).toContainText("rejected");
    expect((await api(request, mgrToken, `/api/donations/${reject.donation_id}`)).data.status).toBe("CANCELLED");
    expect((await api(request, mgrToken, `/api/batches/${ids.reject}`)).data.qty_reserved).toBe(0);
    ids.acceptedDonation = accept.donation_id;
  });

  test("pickup tracking after the NGO accepts (NGO step done through the API)", async ({ page, request }) => {
    const donationId = ids.acceptedDonation!;
    const ngoToken = await apiToken(request, "ngo@restocker.demo", PW.ngo);
    const before = (await api(request, mgrToken, `/api/donations/${donationId}`)).data;
    const ngoOwns = before.ngo_id === 6;
    test.skip(!ngoOwns, "matched NGO is not the demo NGO account");
    const acc = await request.post(`${API}/api/donations/${donationId}/accept`, { headers: { Authorization: `Bearer ${ngoToken}` } });
    expect(acc.status()).toBe(200);

    await signInManager(page);
    await page.goto("/manager/donations");
    await page.getByTestId("tab-accepted").click();
    await page.getByTestId(`pickup-${donationId}`).click();
    await page.getByTestId("confirm-action").click();
    await expect(page.getByTestId("donation-notice")).toContainText("Pickup");
    const after = (await api(request, mgrToken, `/api/donations/${donationId}`)).data;
    expect(after.status).toBe("PICKED_UP");
    const batch = (await api(request, mgrToken, `/api/batches/${after.batch_id}`)).data;
    expect(batch.qty_reserved).toBe(0);
    await page.getByTestId("tab-completed").click();
    await page.locator(`[data-testid=donations-table] [data-row-key="${donationId}"]`).click();
    await expect(page.getByTestId("donation-timeline").locator("li")).toHaveCount(4);
    await expect(page.getByTestId("donation-timeline")).toContainText("Picked up");
    await shot(page, "m09-donation-timeline");
  });
});

test.describe("themes", () => {
  test("dark theme renders dashboard, donations and map", async ({ page }) => {
    await page.emulateMedia({ colorScheme: "dark" });
    await signInManager(page);
    await expect(page.locator("html")).toHaveClass(/dark/);
    await page.waitForTimeout(700);
    await shot(page, "m10-dashboard-dark");
    await page.goto("/manager/donations");
    await page.waitForTimeout(500);
    await shot(page, "m11-donations-dark");
    await page.goto("/manager/ngos");
    await page.waitForTimeout(900);
    await shot(page, "m12-ngos-dark");
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow).toBeLessThanOrEqual(0);
  });
});
