import { expect, test as base } from "@playwright/test";
import type { APIRequestContext, Page } from "@playwright/test";

interface Account {
  id: string;
  owner_name: string;
}

/** Console errors and uncaught exceptions; a CSP violation shows up here too. */
function watchErrors(page: Page): string[] {
  const errors: string[] = [];
  page.on("console", (message) => {
    if (message.type() === "error") errors.push(message.text());
  });
  page.on("pageerror", (error) => errors.push(error.message));
  return errors;
}

/** Open a funded KRW account through the gateway, as a client would. */
export async function fundedAccount(request: APIRequestContext, owner: string, amount: number): Promise<Account> {
  const created = await request.post("/v1/accounts", { data: { owner_name: owner, currency: "KRW" } });
  expect(created.status(), await created.text()).toBe(201);
  const account = (await created.json()) as Account;
  if (amount > 0) {
    const deposit = await request.post("/v1/deposits", {
      data: { account_id: account.id, amount, currency: "KRW", description: "e2e funding" },
      headers: { "Idempotency-Key": crypto.randomUUID() },
    });
    expect(deposit.status(), await deposit.text()).toBe(202);
  }
  return account;
}

export const test = base.extend<{ consoleErrors: string[] }>({
  // API calls in the tests go out as the signed-in owner, like the page's own.
  request: async ({ playwright, baseURL, storageState }, use) => {
    const request = await playwright.request.newContext({ baseURL, storageState });
    await use(request);
    await request.dispose();
  },
  consoleErrors: async ({ page }, use) => {
    const errors = watchErrors(page);
    await use(errors);
    expect(errors, "console errors").toEqual([]);
  },
});

export { expect };
