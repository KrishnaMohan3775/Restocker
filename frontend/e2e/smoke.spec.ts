import { expect, test } from "@playwright/test";

/**
 * Phase 7 read-only smoke test: every route of every role, on desktop and mobile.
 * Fails on browser console errors, page errors, failed API responses (>= 400), duplicate GET requests,
 * missing/duplicated page structure, and horizontal overflow. Sends GET requests only (plus sign-in).
 */
const PW: Record<string, string> = { manager: process.env.DEMO_MANAGER_PASSWORD!, staff: process.env.DEMO_STAFF_PASSWORD!, ngo: process.env.DEMO_NGO_PASSWORD! };
const PAGES: Record<string, string[]> = {
  manager: ["/manager", "/manager/inventory", "/manager/forecasts", "/manager/risk", "/manager/markdowns",
            "/manager/donations", "/manager/workflow", "/manager/ngos", "/manager/analytics"],
  staff: ["/staff", "/staff/inventory", "/staff/at-risk", "/staff/flags", "/staff/activity"],
  ngo: ["/ngo", "/ngo/offers", "/ngo/pickups", "/ngo/history", "/ngo/impact"],
};
// Map tiles are third-party (OpenStreetMap) and may be blocked offline; they are not application errors.
const IGNORED_CONSOLE = [/tile\.openstreetmap\.org/i, /Failed to load resource.*openstreetmap/i];

for (const role of Object.keys(PAGES)) {
  test(`${role}: every page renders cleanly`, async ({ page }) => {
    test.setTimeout(120_000);
    await page.goto(`/login/${role}`);
    await page.getByLabel("Password", { exact: true }).fill(PW[role]);
    await page.getByRole("button", { name: "Log in" }).click();
    await expect(page).toHaveURL(`/${role}`);
    await page.waitForLoadState("networkidle");

    for (const path of PAGES[role]) {
      const errors: string[] = [];
      const failed: string[] = [];
      const gets: Record<string, number> = {};
      const onConsole = (m: { type(): string; text(): string }) => {
        if (m.type() === "error" && !IGNORED_CONSOLE.some((r) => r.test(m.text()))) errors.push(m.text().slice(0, 200));
      };
      const onPageError = (e: Error) => errors.push(`pageerror: ${e.message.slice(0, 200)}`);
      const onResponse = (r: { url(): string; status(): number; request(): { method(): string } }) => {
        const u = new URL(r.url());
        if (!u.pathname.startsWith("/api/")) return;
        if (r.status() >= 400) failed.push(`${r.status()} ${u.pathname}${u.search}`);
        if (r.request().method() === "GET") gets[`${u.pathname}${u.search}`] = (gets[`${u.pathname}${u.search}`] ?? 0) + 1;
      };
      page.on("console", onConsole);
      page.on("pageerror", onPageError);
      page.on("response", onResponse);
      await page.goto(path);
      await page.waitForLoadState("networkidle");
      await page.waitForTimeout(300);
      page.off("console", onConsole);
      page.off("pageerror", onPageError);
      page.off("response", onResponse);

      const dupes = Object.entries(gets).filter(([k, n]) => n > 1 && k !== "/api/auth/me");
      expect(errors, `${path}: console/page errors`).toEqual([]);
      expect(failed, `${path}: failed API responses`).toEqual([]);
      expect(dupes, `${path}: duplicate GET requests`).toEqual([]);
      await expect(page.locator("main"), `${path}: one <main>`).toHaveCount(1);
      await expect(page.locator("main h2.text-2xl"), `${path}: one page heading`).toHaveCount(1);
      await expect(page.getByText("This page could not be displayed")).toHaveCount(0);
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
      expect(overflow, `${path}: horizontal overflow`).toBeLessThanOrEqual(0);
    }
  });
}
