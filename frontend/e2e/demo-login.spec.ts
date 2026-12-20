import { expect, test } from "@playwright/test";

/**
 * One-click demo sign-in on the login page (demo profile, guarded test clone).
 * Covers: each role's button -> its dashboard, session persistence across reload, logout, cross-role
 * access refused, one request per click (no duplicates), loading and error states, and that the normal
 * email/password form remains available.
 */
const ROLES = [
  { key: "manager", button: "demo-login-manager", home: "/manager", marker: "kpi-products-value", foreign: "/staff" },
  { key: "staff", button: "demo-login-staff", home: "/staff", marker: "skpi-sellable-value", foreign: "/manager/donations" },
  { key: "ngo", button: "demo-login-ngo", home: "/ngo", marker: "nkpi-available-value", foreign: "/manager" },
] as const;

for (const r of ROLES) {
  test(`Continue as ${r.key}: dashboard, persistence, access control, logout`, async ({ page }) => {
    const posts: string[] = [];
    page.on("request", (req) => { if (req.method() === "POST" && req.url().includes("/api/auth/demo-login")) posts.push(req.url()); });
    await page.goto("/login/manager");
    await expect(page.getByTestId("demo-quick-access")).toBeVisible();
    await expect(page.getByLabel("Password", { exact: true })).toBeVisible();            // normal login still offered
    await page.getByTestId(r.button).dblclick();                                         // a double click sends ONE request
    await expect(page).toHaveURL(r.home);
    await expect(page.getByTestId(r.marker)).not.toBeEmpty();
    expect(posts.length).toBe(1);
    expect(await page.evaluate(() => Object.keys(localStorage).some((k) => /token|session/i.test(k)))).toBe(false);

    await page.reload();                                                                 // session persists
    await expect(page).toHaveURL(r.home);
    await expect(page.getByTestId(r.marker)).not.toBeEmpty();

    await page.goto(r.foreign);                                                          // another role's area
    await expect(page).toHaveURL("/unauthorized");

    await page.goto(r.home);
    await page.getByRole("button", { name: /log out/i }).first().click();
    await expect(page).toHaveURL(new RegExp(`/login/${r.key}`));
    await page.goto(r.home);                                                             // protected again
    await expect(page).toHaveURL(new RegExp(`/login/${r.key}`));
  });
}

test("loading and error states; buttons re-enable after a failure", async ({ page }) => {
  await page.goto("/login/staff");
  let release!: () => void;
  const gate = new Promise<void>((res) => { release = res; });
  await page.route("**/api/auth/demo-login", async (route) => {
    await gate;
    await route.fulfill({ status: 503, contentType: "application/json",
      body: JSON.stringify({ error: { status: 503, message: "The demo account for this role is not set up" } }) });
  });
  await page.getByTestId("demo-login-staff").click();
  await expect(page.getByTestId("demo-login-staff")).toHaveText("Signing in…");
  await expect(page.getByTestId("demo-login-manager")).toBeDisabled();
  await expect(page.getByTestId("demo-login-ngo")).toBeDisabled();
  release();
  await expect(page.getByTestId("demo-login-error")).toContainText("not set up");
  await expect(page.getByTestId("demo-login-manager")).toBeEnabled();
  await expect(page).toHaveURL("/login/staff");
  await page.unroute("**/api/auth/demo-login");
});
