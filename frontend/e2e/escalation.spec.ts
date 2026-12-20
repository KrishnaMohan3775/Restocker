import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

/**
 * Phase 8 manager discount escalation through the UI, against the REAL backend (demo profile) on a fresh
 * clone with the scenarios, the flag table and the Phase 5.5 + Phase 8 migrations applied.
 * Chain: staff flags a batch -> manager matches and approves (50%) -> NGO rejects -> manager escalates with
 * the slider to 55% -> NGO rejects -> 60% -> NGO accepts (price locked) -> manager records pickup.
 * Every UI step is checked against the API.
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
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/${test.info().project.name}-${name}.png`, fullPage: true });
}
async function signIn(page: Page, who: Who) {
  await page.evaluate(() => sessionStorage.clear()).catch(() => undefined);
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
// eslint-disable-next-line @typescript-eslint/no-explicit-any
async function api<T = any>(request: APIRequestContext, who: Who, path: string, method: "get" | "post" = "get", data?: object): Promise<{ status: number; body: T }> {
  const r = await request[method](`${API}${path}`, { headers: { Authorization: `Bearer ${await token(request, who)}` }, data });
  return { status: r.status(), body: await r.json().catch(() => null) };
}
const money = (v: number) => new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 2 }).format(v);
/** ROUND(original * (100 - pct) / 100, 2), half up, computed in integer cents like the database. */
const priceAt = (original: number, pct: number) => Math.round((Math.round(original * 100) * (100 - pct)) / 100) / 100;

async function ngoRejects(page: Page, id: number) {
  await signIn(page, "ngo");
  await page.goto("/ngo/offers");
  await page.getByTestId(`reject-${id}`).click();
  await page.getByTestId("confirm-reject").click();
  await expect(page.getByTestId("ngo-notice")).toContainText(`#${id} rejected`);
}

async function managerEscalates(page: Page, request: APIRequestContext, id: number, to: number, original: number) {
  await signIn(page, "manager");
  await page.goto("/manager/donations");
  await page.getByTestId("tab-closed").click();
  await page.getByTestId(`escalate-${id}`).click();
  const dlg = page.getByTestId("escalation-dialog");
  const panel = dlg.getByTestId("escalation-panel");
  await expect(panel).toHaveAttribute("data-eligible", "true");
  await expect(panel.getByTestId("current-discount")).toHaveText(`${to - 5}%`);
  const slider = panel.getByTestId("discount-slider");
  await expect(slider).toHaveValue(String(to - 5));                                   // starts at the current discount
  await expect(slider).toHaveAttribute("min", "50");
  await expect(slider).toHaveAttribute("max", "70");
  await expect(slider).toHaveAttribute("step", "5");
  await expect(panel.getByTestId("review-escalation")).toBeDisabled();                 // current level: nothing to confirm
  if (to + 5 <= 70) {
    await slider.fill(String(to + 5));                                                  // skipping a level is not allowed
    await expect(panel.getByTestId("escalation-hint")).toContainText("one step at a time");
    await expect(panel.getByTestId("review-escalation")).toBeDisabled();
  }
  await slider.fill(String(to));
  await expect(panel.getByTestId("selected-discount")).toHaveText(`${to}%`);
  await expect(panel.getByTestId("escalation-hint")).toContainText(money(priceAt(original, to)));
  await shot(page, `e-slider-${to}`);
  await panel.getByTestId("review-escalation").click();
  await expect(panel.getByTestId("escalation-confirm")).toContainText(`${to}% off`);
  await panel.getByTestId("confirm-escalation").click();
  await expect(page.getByTestId("donation-notice")).toContainText(`Offer escalated to ${to}% off`);
  const rounds = (await api(request, "manager", `/api/donations?batch_id=${S.batch}`)).body.data;
  const current = rounds.find((d: { previous_donation_id: number }) => d.previous_donation_id === id);
  expect(current).toMatchObject({ status: "OFFERED", offer_discount_percent: to, offer_unit_price: priceAt(original, to) });
  return current.donation_id as number;
}

const S: { batch?: number; original?: number; flag?: number; d1?: number; d2?: number; d3?: number } = {};

test.describe.serial("discount escalation: staff -> manager -> NGO -> pickup", () => {
  test.beforeEach(() => {
    test.skip(test.info().project.name !== "desktop", "state-changing chain runs once (desktop project)");
  });

  test("staff flags; manager matches and approves at 50% of the original price", async ({ page, request }) => {
    const exp = new Date(); exp.setDate(exp.getDate() + 5);
    const expiry = `${exp.getFullYear()}-${String(exp.getMonth() + 1).padStart(2, "0")}-${String(exp.getDate()).padStart(2, "0")}`;
    const r = await api(request, "staff", "/api/batches", "post", { product_id: 7, qty_received: 9, expiry_date: expiry, risk_score: 0.88 });
    expect(r.status).toBe(201);
    S.batch = r.body.data.batch_id;
    S.original = Number(r.body.data.original_price);
    S.flag = (await api(request, "staff", `/api/batches/${S.batch}/flags`, "post", { reason: "HIGH_RISK" })).body.data.flag_id;

    await signIn(page, "staff");
    await page.goto("/staff/flags");
    await expect(page.getByTestId("flags-table")).toContainText(`#${S.flag}`);

    const m = await api(request, "manager", `/api/batches/${S.batch}/match`, "post");
    expect(m.status).toBe(201);
    S.d1 = m.body.data.donation.donation_id;
    await signIn(page, "manager");
    await page.goto("/manager/donations");
    await page.getByTestId(`review-${S.d1}`).click();
    await expect(page.getByTestId("review-dialog")).toContainText(`50% off · ${money(priceAt(S.original, 50))}`);
    await page.getByTestId("approve-recommendation").click();
    await expect(page.getByTestId("donation-notice")).toContainText("approved");

    // An active offer cannot be escalated: the panel explains why and shows no slider.
    await page.getByTestId("tab-offered").click();
    await page.locator(`[data-testid=donations-table] [data-row-key="${S.d1}"]`).click();
    const panel = page.getByTestId("donation-detail").getByTestId("escalation-panel");
    await expect(panel).toHaveAttribute("data-eligible", "false");
    await expect(panel.getByTestId("escalation-reasons")).toContainText("still active");
    await expect(panel.getByTestId("discount-slider")).toHaveCount(0);
  });

  test("NGO sees 50% off and rejects; manager escalates to 55%", async ({ page, request }) => {
    await signIn(page, "ngo");
    await page.goto("/ngo/offers");
    await expect(page.getByTestId(`ngo-price-${S.d1}`)).toContainText("50% off");
    await ngoRejects(page, S.d1!);
    expect((await api(request, "manager", `/api/batches/${S.batch}`)).body.data.qty_reserved).toBe(0);
    S.d2 = await managerEscalates(page, request, S.d1!, 55, S.original!);
  });

  test("NGO sees the revised 55% offer and the superseded round; rejects; manager escalates to 60%", async ({ page, request }) => {
    await signIn(page, "ngo");
    await page.goto("/ngo/offers");
    await expect(page.getByTestId(`ngo-price-${S.d2}`)).toContainText("55% off");
    await expect(page.getByTestId(`ngo-price-${S.d2}`)).toContainText(money(priceAt(S.original!, 55)));
    await expect(page.getByTestId(`offer-${S.d2}`)).toContainText("Revised offer · round 2");
    await expect(page.getByTestId(`offer-${S.d1}`)).toHaveCount(0);                     // the obsolete round is not offered
    await page.goto("/ngo/history");
    await expect(page.getByTestId(`round-${S.d1}`)).toContainText("Superseded by revised offer (round 2)");
    await shot(page, "e-ngo-history");
    await ngoRejects(page, S.d2!);
    S.d3 = await managerEscalates(page, request, S.d2!, 60, S.original!);
  });

  test("NGO accepts 60%; price locked; manager records pickup (stock deducted only now)", async ({ page, request }) => {
    await signIn(page, "ngo");
    await page.goto("/ngo/offers");
    await page.getByTestId(`accept-${S.d3}`).click();
    await page.getByRole("button", { name: "Accept offer" }).click();
    await expect(page.getByTestId("ngo-notice")).toContainText(`#${S.d3} accepted`);
    expect((await api(request, "ngo", `/api/donations/${S.d3}/accept`, "post")).status).toBe(409);   // never twice

    const before = (await api(request, "manager", `/api/batches/${S.batch}`)).body.data;
    await signIn(page, "manager");
    await page.goto("/manager/donations");
    await page.getByTestId("tab-accepted").click();
    await page.locator(`[data-testid=donations-table] [data-row-key="${S.d3}"]`).click();
    const panel = page.getByTestId("donation-detail").getByTestId("escalation-panel");
    await expect(panel.getByTestId("escalation-reasons")).toContainText("locked");
    await expect(panel.getByTestId("discount-slider")).toHaveCount(0);
    await shot(page, "e-accepted-locked");
    await page.keyboard.press("Escape");
    const qty = (await api(request, "manager", `/api/donations/${S.d3}`)).body.data.qty;
    await page.getByTestId(`pickup-${S.d3}`).click();
    await page.getByTestId("confirm-action").click();
    await expect(page.getByTestId("donation-notice")).toContainText("Pickup");
    const after = (await api(request, "manager", `/api/batches/${S.batch}`)).body.data;
    expect([after.qty_remaining, after.qty_reserved]).toEqual([before.qty_remaining - qty, before.qty_reserved - qty]);
    const d = (await api(request, "manager", `/api/donations/${S.d3}`)).body.data;
    expect([d.status, d.offer_discount_percent, d.offer_unit_price]).toEqual(["PICKED_UP", 60, priceAt(S.original!, 60)]);
    expect((await api(request, "manager", `/api/donations/${S.d3}/escalate`, "post", { discount_percent: 65, confirm: true })).status).toBe(409);
  });
});
