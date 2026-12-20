import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

/**
 * Phase 5.5 cross-role workflow against the REAL backend (demo profile) on a fresh clone with the
 * scenarios, the Phase 5.3 flag table and the Phase 5.5 migration applied (see frontend/README.md).
 * The serial chain creates its own batches through the existing receive endpoint, so it does not
 * depend on the other specs. Every UI step is checked against the API.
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
async function token(request: APIRequestContext, who: Who) {
  if (!tokens[who]) {
    const r = await request.post(`${API}/api/auth/login`, { data: { email: ACC[who].email, password: ACC[who].pw } });
    expect(r.status()).toBe(200);
    tokens[who] = (await r.json()).data.access_token;
  }
  return tokens[who]!;
}
async function api<T = any>(request: APIRequestContext, who: Who, path: string, method: "get" | "post" = "get", data?: object): Promise<{ status: number; body: T }> {
  const r = await request[method](`${API}${path}`, { headers: { Authorization: `Bearer ${await token(request, who)}` }, data });
  return { status: r.status(), body: await r.json().catch(() => null) };
}
const batch = async (request: APIRequestContext, id: number) => (await api(request, "manager", `/api/batches/${id}`)).body.data;

test.describe("workflow monitor (read only)", () => {
  test("monitor KPIs equal the workflow summary", async ({ page, request }) => {
    const s = (await api(request, "manager", "/api/workflow/summary")).body.data;
    await signIn(page, "manager");
    await page.goto("/manager/workflow");
    await expect(page.getByTestId("wf-open-flags-value")).toHaveText(String(s.flags_by_status?.OPEN ?? 0));
    await expect(page.getByTestId("wf-pending-value")).toHaveText(String(s.donations_by_status.PENDING_APPROVAL ?? 0));
    await expect(page.getByTestId("wf-picked-value")).toHaveText(new Intl.NumberFormat("en-IN").format(s.donations_by_status.PICKED_UP ?? 0));
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
  });

  test("staff and NGO cannot open the monitor", async ({ page }) => {
    for (const who of ["staff", "ngo"] as const) {
      await signIn(page, who);
      await page.goto("/manager/workflow");
      await expect(page).toHaveURL("/unauthorized");
    }
  });
});

test.describe.serial("staff flag -> manager -> NGO -> pickup", () => {
  test.beforeEach(() => {
    test.skip(test.info().project.name !== "desktop", "state-changing chain runs once (desktop project)");
  });
  const S: { good?: number; low?: number; goodFlag?: number; lowFlag?: number; donation?: any } = {};

  test("staff flag an eligible and an ineligible batch", async ({ page, request }) => {
    const exp = new Date(); exp.setDate(exp.getDate() + 4);
    const expiry = `${exp.getFullYear()}-${String(exp.getMonth() + 1).padStart(2, "0")}-${String(exp.getDate()).padStart(2, "0")}`;
    for (const [key, risk] of [["good", 0.9], ["low", 0.55]] as const) {
      const r = await api(request, "staff", "/api/batches", "post", { product_id: 7, qty_received: 14, expiry_date: expiry, risk_score: risk });
      expect(r.status).toBe(201);
      S[key] = r.body.data.batch_id;
    }
    await signIn(page, "staff");
    await page.goto("/staff/at-risk");
    await page.getByRole("radio", { name: "≥ 0.50" }).click();
    for (const [id, reason] of [[S.good!, "HIGH_RISK"], [S.low!, "SLOW_MOVING"]] as const) {
      await page.getByTestId(`flag-${id}`).click();
      await page.getByTestId(`reason-${reason}`).check();
      await page.getByTestId("submit-flag").click();
      await expect(page.getByTestId("flag-notice")).toContainText(`Batch #${id}`);
      await expect(page.getByTestId(`flagged-${id}`)).toBeVisible();
    }
    const flags = (await api(request, "manager", "/api/flags?status=OPEN")).body.data;
    S.goodFlag = flags.find((f: any) => f.batch_id === S.good).flag_id;
    S.lowFlag = flags.find((f: any) => f.batch_id === S.low).flag_id;
  });

  test("manager: ineligible flag is explained and cannot be matched; threshold unchanged", async ({ page, request }) => {
    await signIn(page, "manager");
    await page.goto("/manager/workflow");
    const row = page.locator(`[data-testid=wf-flags-table] [data-row-key="${S.lowFlag}"]`);
    await expect(row).toContainText("Not eligible");
    await expect(row).toContainText("risk score is at least 0.70");
    await page.getByTestId(`wf-review-${S.lowFlag}`).click();
    const dlg = page.getByTestId("flag-review");
    await expect(dlg.locator("[data-rule=risk_ok]")).toHaveAttribute("data-passed", "false");
    await expect(dlg.getByTestId("match-batch")).toBeDisabled();
    await shot(page, "w01-ineligible-review");
    await dlg.getByTestId("resolve-not-eligible").click();
    await expect(page.getByTestId("resolve-outcome")).toHaveValue("NOT_ELIGIBLE");
    await page.getByTestId("confirm-resolve").click();
    await expect(page.getByTestId("workflow-notice")).toContainText(`Flag #${S.lowFlag} resolved`);
    expect((await api(request, "manager", `/api/donations?batch_id=${S.low}`)).body.count).toBe(0);
    expect(Number((await batch(request, S.low!)).risk_score)).toBeCloseTo(0.55, 4);
    expect((await api(request, "manager", `/api/batches/${S.low}/match`, "post")).status).toBe(409);
  });

  test("manager matches the eligible flag, links the outcome, approves (reserves stock)", async ({ page, request }) => {
    const before = await batch(request, S.good!);
    await signIn(page, "manager");
    await page.goto("/manager/workflow");
    await expect(page.locator(`[data-testid=wf-flags-table] [data-row-key="${S.goodFlag}"]`)).toContainText("Eligible");
    await page.getByTestId(`wf-review-${S.goodFlag}`).click();
    const dlg = page.getByTestId("flag-review");
    await expect(dlg.getByTestId("eligibility")).toContainText("Eligible");
    await dlg.getByTestId("match-batch").click();
    await expect(dlg.getByTestId("match-result")).toContainText("pending approval");
    const pend = (await api(request, "manager", `/api/donations?status=PENDING_APPROVAL&batch_id=${S.good}`)).body.data;
    expect(pend.length).toBe(1);
    S.donation = pend[0];
    expect(await batch(request, S.good!)).toMatchObject({ qty_reserved: before.qty_reserved });   // matching reserves nothing
    await expect(dlg.getByTestId("flag-review-timeline")).toContainText("Matched");
    await shot(page, "w02-matched");
    await dlg.getByTestId("resolve-donated").click();
    await expect(page.getByTestId("resolve-outcome")).toHaveValue("DONATION_OFFERED");
    await page.getByTestId("confirm-resolve").click();
    await expect(page.getByTestId("workflow-notice")).toContainText(`Flag #${S.goodFlag} resolved`);
    const flag = (await api(request, "manager", `/api/flags/${S.goodFlag}`)).body.data;
    expect([flag.resolution_outcome, flag.resolution_donation_id]).toEqual(["DONATION_OFFERED", S.donation.donation_id]);

    await page.goto("/manager/donations");
    await page.getByTestId(`review-${S.donation.donation_id}`).click();
    await page.getByTestId("approve-recommendation").click();
    await expect(page.getByTestId("donation-notice")).toContainText("approved");
    expect((await batch(request, S.good!)).qty_reserved).toBe(before.qty_reserved + S.donation.qty);
  });

  test("NGO accepts (no inventory change); manager records pickup (deducts)", async ({ page, request }) => {
    const d = S.donation;
    const reserved = await batch(request, S.good!);
    await signIn(page, "ngo");
    await page.goto("/ngo/offers");
    await page.getByTestId(`accept-${d.donation_id}`).click();
    await page.getByTestId("confirm-action").click();
    await expect(page.getByTestId("ngo-notice")).toContainText("accepted");
    expect(await batch(request, S.good!)).toMatchObject({ qty_remaining: reserved.qty_remaining, qty_reserved: reserved.qty_reserved });

    await signIn(page, "manager");
    await page.goto("/manager/donations");
    await page.getByTestId("tab-accepted").click();
    await page.getByTestId(`pickup-${d.donation_id}`).click();
    await page.getByTestId("confirm-action").click();
    await expect(page.getByTestId("donation-notice")).toContainText("Pickup");
    expect(await batch(request, S.good!)).toMatchObject({ qty_remaining: reserved.qty_remaining - d.qty, qty_reserved: reserved.qty_reserved - d.qty });
    await page.getByTestId("tab-completed").click();
    await page.locator(`[data-testid=donations-table] [data-row-key="${d.donation_id}"]`).click();
    const tl = page.getByTestId("donation-timeline");
    await expect(tl).toHaveAttribute("data-source", "events");
    // matched, offered, accepted, picked up + the flag resolution that references this donation
    await expect(tl.locator("li")).toHaveCount(5);
    await expect(tl.locator("li[data-action=FLAG_RESOLVED]")).toContainText("Donation offered");
    await expect(tl).toContainText(ACC.ngo.email);                                      // manager sees actors
    await shot(page, "w03-manager-trail");
  });

  test("staff and NGO see the outcome with role labels only", async ({ page, request }) => {
    const ev = (await api(request, "manager", `/api/workflow/events?flag_id=${S.goodFlag}`)).body.data.map((e: any) => e.action);
    expect(ev).toEqual(["FLAG_RAISED", "DONATION_MATCHED", "FLAG_RESOLVED", "DONATION_OFFERED", "DONATION_ACCEPTED", "DONATION_PICKED_UP"]);

    await signIn(page, "staff");
    await page.goto("/staff/flags");
    await page.getByRole("radio", { name: "Resolved" }).click();
    await page.locator(`[data-testid=flags-table] [data-row-key="${S.goodFlag}"]`).click();
    const detail = page.getByTestId("flag-detail");
    await expect(detail.getByTestId("flag-outcome")).toHaveText("Donation offered");
    const tl = detail.getByTestId("flag-timeline");
    for (const t of ["Flagged for review", "Matched to an NGO", "Offered to the NGO", "Accepted by the NGO", "Picked up by the NGO", "Review closed by the manager"]) {
      await expect(tl).toContainText(t);
    }
    await expect(detail).not.toContainText(ACC.manager.email);
    await expect(detail).not.toContainText(ACC.ngo.email);
    await shot(page, "w04-staff-history");
    await page.keyboard.press("Escape");
    await page.locator(`[data-testid=flags-table] [data-row-key="${S.lowFlag}"]`).click();
    await expect(page.getByTestId("flag-detail").getByTestId("flag-outcome")).toHaveText("Not eligible for donation");

    await signIn(page, "ngo");
    await page.goto("/ngo/pickups");
    await page.locator(`[data-testid=pickups-done-table] [data-row-key="${S.donation.donation_id}"]`).click();
    const ntl = page.getByTestId("ngo-timeline");
    await expect(ntl).toHaveAttribute("data-source", "events");
    await expect(ntl).toContainText("Accepted by you");
    await expect(ntl).not.toContainText(ACC.manager.email);
    await expect(ntl).not.toContainText("Matched");                                    // pre-offer steps are not the NGO's
  });
});
