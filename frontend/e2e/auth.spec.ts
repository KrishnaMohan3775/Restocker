import { expect, test, type Page } from "@playwright/test";

const API = process.env.VITE_API_BASE_URL ?? "http://127.0.0.1:5000";
const SHOTS = process.env.SCREENSHOT_DIR; // optional: where to save review screenshots
const ACCOUNTS = {
  manager: { email: "manager@restocker.demo", password: process.env.DEMO_MANAGER_PASSWORD, home: "/manager", role: "Manager" },
  staff: { email: "staff@restocker.demo", password: process.env.DEMO_STAFF_PASSWORD, home: "/staff", role: "Staff" },
  ngo: { email: "ngo@restocker.demo", password: process.env.DEMO_NGO_PASSWORD, home: "/ngo", role: "NGO" },
} as const;
type Key = keyof typeof ACCOUNTS;

test.beforeAll(() => {
  for (const [k, a] of Object.entries(ACCOUNTS)) {
    if (!a.password) throw new Error(`set DEMO_${k.toUpperCase()}_PASSWORD (demo passwords are never stored in the repo)`);
  }
});

async function shot(page: Page, name: string) {
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/${test.info().project.name}-${name}.png`, fullPage: false });
}

async function signIn(page: Page, key: Key) {
  const a = ACCOUNTS[key];
  await page.goto(`/login/${key}`);
  await expect(page.getByLabel("Email")).toHaveValue(a.email);            // prefilled, never the password
  await expect(page.getByLabel("Password", { exact: true })).toHaveValue("");
  await page.getByLabel("Password", { exact: true }).fill(a.password!);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page).toHaveURL(a.home);
}

const token = (page: Page) => page.evaluate(() => JSON.parse(sessionStorage.getItem("restocker-session") ?? "null")?.token as string | undefined);

test.describe("onboarding", () => {
  test("welcome -> get started -> role selection -> login, with back navigation", async ({ page }) => {
    const errors: string[] = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await page.goto("/");
    await expect(page.getByRole("heading", { name: "RESTOCKER" })).toBeVisible();
    await expect(page.getByText("A smarter way to manage inventory")).toBeVisible();
    await page.waitForTimeout(800);                                          // let the entry animation settle
    await shot(page, "01-welcome");
    await page.getByRole("button", { name: /GET STARTED/ }).click();
    await expect(page).toHaveURL("/roles");
    await expect(page.getByRole("heading", { name: "Welcome to RESTOCKER" })).toBeVisible();
    for (const k of ["manager", "staff", "ngo"]) await expect(page.getByTestId(`role-${k}`)).toBeVisible();
    await page.waitForTimeout(600);
    await shot(page, "02-roles");
    await page.getByTestId("role-ngo").click();
    await expect(page).toHaveURL("/login/ngo");
    await expect(page.getByLabel("Email")).toHaveValue("ngo@restocker.demo");
    await expect(page.getByTestId("backend-profile")).toContainText("demo");
    await shot(page, "03-login-ngo");
    await page.getByRole("link", { name: "Back to role selection" }).click();
    await expect(page).toHaveURL("/roles");
    await page.getByRole("link", { name: "Back" }).click();
    await expect(page).toHaveURL("/");
    expect(errors).toEqual([]);
  });

  test("no horizontal overflow on onboarding pages", async ({ page }) => {
    for (const path of ["/", "/roles", "/login/manager"]) {
      await page.goto(path);
      await page.waitForTimeout(400);
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
      expect(overflow, path).toBeLessThanOrEqual(0);
    }
  });
});

test.describe("authentication", () => {
  for (const key of Object.keys(ACCOUNTS) as Key[]) {
    test(`${key} signs in and reaches ${ACCOUNTS[key].home}`, async ({ page }) => {
      await signIn(page, key);
      await expect(page.getByTestId("user-role")).toHaveText(ACCOUNTS[key].role);
      if (key === "manager") {
        // Manager home is the operational dashboard since Phase 5.2.
        await expect(page.getByTestId("kpi-products-value")).not.toBeEmpty();
      } else if (key === "staff") {
        // Staff home is the staff dashboard since Phase 5.3.
        await expect(page.getByTestId("skpi-sellable-value")).not.toBeEmpty();
      } else {
        // NGO home is the NGO dashboard since Phase 5.4; the account's NGO comes from the backend.
        await expect(page.getByTestId("ngo-identity")).toContainText("NGO #6");
        await expect(page.getByTestId("nkpi-available-value")).not.toBeEmpty();
      }
      await shot(page, `04-home-${key}`);
      await page.reload();                                                     // session persists in this tab
      await expect(page).toHaveURL(ACCOUNTS[key].home);
      await expect(page.getByTestId("user-role")).toHaveText(ACCOUNTS[key].role);
    });
  }

  test("wrong password is rejected by the backend", async ({ page }) => {
    await page.goto("/login/manager");
    await page.getByLabel("Password", { exact: true }).fill("definitely-not-the-password");
    await page.getByRole("button", { name: "Log in" }).click();
    await expect(page.getByRole("alert")).toContainText("Invalid email or password.");
    await expect(page).toHaveURL("/login/manager");
    expect(await token(page)).toBeUndefined();
    await expect(page.getByLabel("Password", { exact: true })).toHaveValue("");
  });

  test("show/hide password toggles the field type", async ({ page }) => {
    await page.goto("/login/staff");
    const field = page.getByLabel("Password", { exact: true });
    await field.fill("abc");
    await expect(field).toHaveAttribute("type", "password");
    await page.getByRole("button", { name: "Show password" }).click();
    await expect(field).toHaveAttribute("type", "text");
  });
});

test.describe("authorization", () => {
  test("protected routes reject unauthenticated users", async ({ page }) => {
    for (const [path, slug] of [["/manager", "manager"], ["/staff", "staff"], ["/ngo", "ngo"]]) {
      await page.goto(path);
      await expect(page).toHaveURL(`/login/${slug}`);
    }
  });

  test("manual URLs cannot open another role's area; the backend also refuses", async ({ page, request }) => {
    await signIn(page, "staff");
    for (const path of ["/manager", "/ngo"]) {
      await page.goto(path);
      await expect(page).toHaveURL("/unauthorized");
      await expect(page.getByTestId("unauthorized-message")).toContainText("Staff account cannot open");
    }
    await shot(page, "05-unauthorized");
    const t = await token(page);
    const denied = await request.post(`${API}/api/donations/match`, { headers: { Authorization: `Bearer ${t}` } });
    expect(denied.status()).toBe(403);                                        // hiding UI is not the security boundary
    await page.goto("/staff");
    await expect(page).toHaveURL("/staff");
  });

  test("after login the user is returned to the requested page of their own area", async ({ page }) => {
    await page.goto("/manager");
    await expect(page).toHaveURL("/login/manager");
    await page.getByLabel("Password", { exact: true }).fill(ACCOUNTS.manager.password!);
    await page.getByRole("button", { name: "Log in" }).click();
    await expect(page).toHaveURL("/manager");
  });
});

test.describe("session lifecycle", () => {
  test("logout revokes the token on the backend", async ({ page, request }) => {
    await signIn(page, "manager");
    const t = await token(page);
    expect((await request.get(`${API}/api/auth/me`, { headers: { Authorization: `Bearer ${t}` } })).status()).toBe(200);
    await page.getByTestId("logout").click();
    await expect(page).toHaveURL("/login/manager");
    await expect(page.getByText("You have been signed out.")).toBeVisible();
    expect(await token(page)).toBeUndefined();
    expect((await request.get(`${API}/api/auth/me`, { headers: { Authorization: `Bearer ${t}` } })).status()).toBe(401);
    await page.goto("/manager");
    await expect(page).toHaveURL("/login/manager");
  });

  test("a session ended on the server is detected and the user is sent to sign in", async ({ page, request }) => {
    await signIn(page, "ngo");
    const t = await token(page);
    await request.post(`${API}/api/auth/logout`, { headers: { Authorization: `Bearer ${t}` } });   // revoked elsewhere
    await page.reload();
    await expect(page).toHaveURL(/\/login\/ngo\?reason=expired$/);
    await expect(page.getByText("Your session has ended. Please sign in again.")).toBeVisible();
    expect(await token(page)).toBeUndefined();
  });

  test("a locally expired session is discarded", async ({ page }) => {
    await signIn(page, "staff");
    await page.evaluate(() => {
      const s = JSON.parse(sessionStorage.getItem("restocker-session")!);
      s.expiresAt = new Date(Date.now() - 1000).toISOString();
      sessionStorage.setItem("restocker-session", JSON.stringify(s));
    });
    await page.reload();
    await expect(page).toHaveURL(/\/login\/staff/);
  });
});

test.describe("theme", () => {
  test("toggle switches instantly and persists after reload", async ({ page }) => {
    await page.emulateMedia({ colorScheme: "light" });
    await signIn(page, "manager");
    const html = page.locator("html");
    await expect(html).not.toHaveClass(/dark/);
    await page.waitForTimeout(400);
    await shot(page, "06-shell-light");
    await page.getByTestId("theme-toggle").click();
    await expect(html).toHaveClass(/dark/);
    expect(await page.evaluate(() => localStorage.getItem("restocker-theme"))).toBe("dark");
    const bg = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
    expect(bg).toBe("rgb(17, 24, 39)");                                        // #111827
    await shot(page, "07-shell-dark");
    await page.reload();
    await expect(html).toHaveClass(/dark/);
    await page.getByTestId("theme-toggle").click();
    await expect(html).not.toHaveClass(/dark/);
    expect(await page.evaluate(() => getComputedStyle(document.body).backgroundColor)).toBe("rgb(244, 246, 248)"); // #F4F6F8
  });

  test("first visit follows the system preference", async ({ browser }) => {
    for (const scheme of ["dark", "light"] as const) {
      const ctx = await browser.newContext({ colorScheme: scheme });
      const p = await ctx.newPage();
      await p.goto("/");
      if (scheme === "dark") await expect(p.locator("html")).toHaveClass(/dark/);
      else await expect(p.locator("html")).not.toHaveClass(/dark/);
      expect(await p.evaluate(() => localStorage.getItem("restocker-theme"))).toBeNull();
      if (scheme === "dark") await shot(p, "08-welcome-dark");
      await ctx.close();
    }
  });
});

test.describe("application shell", () => {
  test("sidebar, navigation and responsive behaviour", async ({ page }, info) => {
    await signIn(page, "manager");
    await expect(page.getByTestId("page-title")).toHaveText("Dashboard");
    if (info.project.name === "mobile") {
      await expect(page.getByTestId("sidebar")).toBeHidden();
      await page.getByTestId("open-menu").click();
      const drawer = page.getByTestId("mobile-sidebar");
      await expect(drawer.getByRole("link", { name: "Dashboard" })).toBeVisible();
      await expect(drawer.getByText("Forecasts")).toBeVisible();
      await page.waitForTimeout(350);                                        // let the slide-in finish
      await shot(page, "09-mobile-drawer");
      await page.getByRole("button", { name: "Close menu" }).click();
      await expect(drawer).not.toBeInViewport();
    } else {
      const sidebar = page.getByTestId("sidebar");
      await expect(sidebar).toBeVisible();
      await expect(sidebar.getByRole("link", { name: "Dashboard" })).toBeVisible();
      await page.getByRole("button", { name: "Collapse sidebar" }).click();
      await expect(sidebar).toHaveAttribute("data-collapsed", "true");
      await page.getByRole("button", { name: "Expand sidebar" }).click();
      await expect(sidebar).toHaveAttribute("data-collapsed", "false");
    }
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow).toBeLessThanOrEqual(0);
  });

  test("each role gets its own navigation", async ({ page }) => {
    await signIn(page, "ngo");
    const nav = page.getByRole("navigation", { name: "Main" }).first();
    await expect(page.getByText("Donation offers").first()).toBeAttached();
    await expect(nav.getByText("Forecasts")).toHaveCount(0);
  });
});
