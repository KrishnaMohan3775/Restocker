import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

/**
 * Phase 6 integration paths not covered elsewhere, against the REAL backend (demo profile) on a fresh
 * restocker_test_demo_p6* clone (scenarios, flag table, Phase 5.5 migration, demo accounts).
 * Batches are created through the existing receive endpoint; every UI step is checked against the API.
 *   1. cancellation through the manager UI (offered donation) and its visibility to the NGO
 *   2. rejection path across roles: staff flag -> manager approve (UI) -> NGO reject (UI) -> staff sees it
 *   3. insufficient stock at approval (after a FEFO sale), refused by the procedure, shown in the UI
 */

const API = process.env.VITE_API_BASE_URL ?? "http://127.0.0.1:5000";
const SHOTS = process.env.SCREENSHOT_DIR;
const ACC = {
  manager: { email: "manager@restocker.demo", pw: process.env.DEMO_MANAGER_PASSWORD! },
  staff: { email: "staff@restocker.demo", pw: process.env.DEMO_STAFF_PASSWORD! },
  ngo: { email: "ngo@restocker.demo", pw: process.env.DEMO_NGO_PASSWORD! },
};
type Who = keyof typeof ACC;

async function shot(page: Page, name: string) {
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/${test.info().project.name}-${name}.png` });
}
async function signIn(page: Page, who: Who) {
  await page.evaluate(() => sessionStorage.clear()).catch(() => undefined);
  await page.goto(`/login/${who}`);
  await page.getByLabel("Password", { exact: true }).fill(ACC[who].pw);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page).toHaveURL(`/${who}`);
}
const tokens: Partial<Record<Who, string>> = {};
async function call(request: APIRequestContext, who: Who, path: string, method: "get" | "post" = "get", data?: object) {
  if (!tokens[who]) {
    const r = await request.post(`${API}/api/auth/login`, { data: { email: ACC[who].email, password: ACC[who].pw } });
    tokens[who] = (await r.json()).data.access_token;
  }
  const r = await request[method](`${API}${path}`, { headers: { Authorization: `Bearer ${tokens[who]}` }, data });
  return { status: r.status(), body: await r.json().catch(() => null) };
}
const batch = async (request: APIRequestContext, id: number) => (await call(request, "manager", `/api/batches/${id}`)).body.data;
const isoIn = (days: number) => {
  const d = new Date(); d.setDate(d.getDate() + days);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};
async function receive(request: APIRequestContext, qty: number, days: number) {
  const r = await call(request, "staff", "/api/batches", "post", { product_id: 7, qty_received: qty, expiry_date: isoIn(days), risk_score: 0.9 });
  expect(r.status).toBe(201);
  return r.body.data.batch_id as number;
}
async function match(request: APIRequestContext, batchId: number) {
  const r = await call(request, "manager", `/api/batches/${batchId}/match`, "post");
  expect(r.status, JSON.stringify(r.body)).toBe(201);
  return r.body.data.donation;
}

test.describe.serial("Phase 6 lifecycle paths", () => {
  test.beforeEach(() => {
    test.skip(test.info().project.name !== "desktop", "state-changing tests run once (desktop project)");
  });

  test("manager cancels an offered donation in the UI; reservation released; NGO sees it closed", async ({ page, request }) => {
    const x = await receive(request, 10, 4);
    const d = await match(request, x);
    expect((await call(request, "manager", `/api/donations/${d.donation_id}/approve`, "post")).status).toBe(200);
    expect((await batch(request, x)).qty_reserved).toBe(d.qty);

    await signIn(page, "manager");
    await page.goto("/manager/donations");
    await page.getByTestId("tab-offered").click();
    await page.getByTestId(`cancel-${d.donation_id}`).click();
    await page.getByTestId("confirm-action").click();
    await expect(page.getByTestId("donation-notice")).toContainText(`Donation #${d.donation_id} cancelled`);
    await expect(page.locator(`[data-testid=donations-table] [data-row-key="${d.donation_id}"]`)).toHaveCount(0);
    expect((await call(request, "manager", `/api/donations/${d.donation_id}`)).body.data.status).toBe("CANCELLED");
    expect((await batch(request, x)).qty_reserved).toBe(0);
    await page.getByTestId("tab-closed").click();
    await expect(page.locator(`[data-testid=donations-table] [data-row-key="${d.donation_id}"]`)).toContainText("Cancelled");
    await shot(page, "p01-cancelled");

    await signIn(page, "ngo");
    await page.goto("/ngo/offers");
    await expect(page.getByTestId(`offer-${d.donation_id}`)).toHaveCount(0);
    await page.goto("/ngo/history");
    await page.getByTestId("hist-CANCELLED").click();
    await expect(page.locator(`[data-testid=history-table] [data-row-key="${d.donation_id}"]`)).toContainText("Cancelled");
  });

  test("rejection path across roles: staff flag, manager approves (server rules shown), NGO rejects", async ({ page, request }) => {
    const x = await receive(request, 11, 4);
    await signIn(page, "staff");
    await page.goto("/staff/at-risk");
    await page.getByTestId(`flag-${x}`).click();
    await page.getByTestId("reason-HIGH_RISK").check();
    await page.getByTestId("submit-flag").click();
    await expect(page.getByTestId(`flagged-${x}`)).toBeVisible();
    const flagId = (await call(request, "manager", `/api/flags?batch_id=${x}&status=OPEN`)).body.data[0].flag_id;

    const d = await match(request, x);
    await signIn(page, "manager");
    await page.goto("/manager/donations");
    await page.getByTestId(`review-${d.donation_id}`).click();
    const reasons = page.getByTestId("match-reasons");
    await expect(reasons.locator("[data-rule=risk_ok]")).toHaveAttribute("data-passed", "true");     // server verdict
    await expect(reasons.locator("[data-rule=expiry_ok]")).toHaveAttribute("data-passed", "true");
    await expect(reasons).toContainText("50%");
    await shot(page, "p02-review-server-rules");
    await page.getByTestId("approve-recommendation").click();
    await expect(page.getByTestId("donation-notice")).toContainText("approved");
    expect((await batch(request, x)).qty_reserved).toBe(d.qty);

    await signIn(page, "ngo");
    await page.goto("/ngo/offers");
    await page.getByTestId(`reject-${d.donation_id}`).click();
    await page.getByTestId("reject-reason").fill("Kitchen closed for repairs");
    await page.getByTestId("confirm-reject").click();
    await expect(page.getByTestId("ngo-notice")).toContainText("rejected");
    const after = (await call(request, "manager", `/api/donations/${d.donation_id}`)).body.data;
    expect([after.status, after.rejection_reason]).toEqual(["REJECTED", "Kitchen closed for repairs"]);
    expect((await batch(request, x)).qty_reserved).toBe(0);

    await signIn(page, "staff");
    await page.goto("/staff/flags");
    await page.locator(`[data-testid=flags-table] [data-row-key="${flagId}"]`).click();
    const tl = page.getByTestId("flag-timeline");
    await expect(tl).toContainText("Rejected by the NGO");
    await expect(tl).not.toContainText("Kitchen closed");                                          // no NGO free text for staff
    await expect(page.getByTestId("flag-detail")).not.toContainText(ACC.manager.email);
    await shot(page, "p03-staff-sees-rejection");
  });

  test("insufficient stock at approval is refused by the procedure and explained in the UI", async ({ page, request }) => {
    const x = await receive(request, 12, 2);
    const d = await match(request, x);
    // FEFO sale: consume every product-7 batch ahead of x, then leave x one unit short of the donation.
    const today = isoIn(0);
    const rows = [...(await call(request, "manager", "/api/batches?product_id=7&status=ACTIVE")).body.data,
                  ...(await call(request, "manager", "/api/batches?product_id=7&status=LOW_STOCK")).body.data];
    const target = rows.find((b: any) => b.batch_id === x);
    const key = (b: any) => [b.expiry_date ?? "9999-12-31", b.received_date, String(b.batch_id).padStart(9, "0")].join("|");
    const ahead = rows.filter((b: any) => b.qty_available > 0 && (!b.expiry_date || b.expiry_date >= today) && key(b) < key(target))
      .reduce((t: number, b: any) => t + b.qty_available, 0);
    const sale = await call(request, "staff", "/api/sales", "post", { product_id: 7, quantity: ahead + target.qty_available - (d.qty - 1), channel: "IN_STORE" });
    expect(sale.status).toBe(201);
    expect((await batch(request, x)).qty_available).toBe(d.qty - 1);

    await signIn(page, "manager");
    await page.goto("/manager/donations");
    await page.getByTestId(`review-${d.donation_id}`).click();
    await page.getByTestId("approve-recommendation").click();
    await expect(page.getByTestId("donation-notice")).toContainText("Insufficient unreserved inventory");
    expect((await call(request, "manager", `/api/donations/${d.donation_id}`)).body.data.status).toBe("PENDING_APPROVAL");
    expect((await batch(request, x)).qty_reserved).toBe(0);
    await shot(page, "p04-insufficient-stock");
  });
});
