import { expect, test as setup } from "@playwright/test";

import { AUTH_FILE, msUntilNextCode, ownerCredentials, totp } from "./owner";

setup("sign in as the owner", async ({ page }) => {
  setup.setTimeout(90_000); // may wait for a fresh code
  const { password, secret } = ownerCredentials();
  await page.goto("/");
  await page.getByLabel("Password").fill(password);
  for (let attempt = 1; ; attempt++) {
    await page.getByLabel("6-digit code").fill(totp(secret));
    await page.getByRole("button", { name: "Sign in" }).click();
    const signedIn = page.getByRole("navigation", { name: "Main" });
    await expect(signedIn.or(page.getByRole("alert"))).toBeVisible();
    if (await signedIn.isVisible()) break;
    // This code was already used (a retry within the same 30 s): wait for the next one.
    expect(attempt, await page.getByRole("alert").innerText()).toBeLessThan(2);
    await page.waitForTimeout(msUntilNextCode());
  }
  await page.context().storageState({ path: AUTH_FILE });
});
