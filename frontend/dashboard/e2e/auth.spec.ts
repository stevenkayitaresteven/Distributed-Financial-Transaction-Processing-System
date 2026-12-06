import { expect, test } from "./fixtures";
import { msUntilNextCode, ownerCredentials, totp } from "./owner";

test.describe("a browser that is not signed in", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test("sees only the sign-in form, and the API refuses it", async ({ page, consoleErrors }) => {
    await page.goto("/payments");
    await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
    await expect(page.getByRole("navigation", { name: "Main" })).toHaveCount(0);
    expect((await page.request.get("/v1/accounts")).status()).toBe(401);
    expect((await page.request.get("/health/system")).status()).toBe(401);
    expect(consoleErrors).toEqual([]);
  });

  test("signs in, lands on the page it asked for, and signs out", async ({ page }) => {
    test.setTimeout(90_000);
    const { password, secret } = ownerCredentials();
    await page.goto("/ledger");
    // The setup signed in with the current code a moment ago: use the next one.
    await page.waitForTimeout(msUntilNextCode());
    await page.getByLabel("Password").fill(password);
    await page.getByLabel("6-digit code").fill(totp(secret));
    await page.getByRole("button", { name: "Sign in" }).click();
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Ledger");
    await expect(page.getByTitle(/^Live event feed: live/)).toBeVisible();

    await page.getByRole("button", { name: "Sign out" }).click();
    await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
    expect((await page.request.get("/v1/accounts")).status()).toBe(401);
  });
});
