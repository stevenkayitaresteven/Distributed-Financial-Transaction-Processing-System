import { expect, fundedAccount, test } from "./fixtures";

test("a transfer sent from the dashboard completes and posts balanced", async ({ page, request }) => {
  const suffix = Date.now().toString(36);
  const payer = await fundedAccount(request, `e2e-payer-${suffix}`, 50_000);
  const payee = await fundedAccount(request, `e2e-payee-${suffix}`, 0);

  await page.goto("/transfers");
  await page.getByLabel("From account").selectOption(payer.id);
  await page.getByLabel("To account").selectOption(payee.id);
  await page.getByLabel("Amount").fill("12345");
  await page.getByRole("button", { name: "Send transfer" }).click();

  const result = page.getByRole("status").filter({ hasText: "Payment ID" });
  await expect(result).toContainText("₩12,345");
  await expect(result).toContainText("Completed");

  // The live tracker picks the payment up from the event feed.
  await expect(page.getByRole("row").filter({ hasText: `e2e-payer-${suffix}` }).first()).toContainText("Completed");

  // Its detail page: the journey and a balanced double entry.
  await result.getByRole("link", { name: /follow it through the pipeline/i }).click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("₩12,345");
  await expect(page.getByText("PAYMENT_COMPLETED")).toBeVisible();
  await expect(page.getByText("balanced", { exact: true })).toBeVisible();
});

test("a transfer larger than the balance is declined", async ({ page, request }) => {
  const suffix = Date.now().toString(36);
  const payer = await fundedAccount(request, `e2e-short-${suffix}`, 1_000);
  const payee = await fundedAccount(request, `e2e-dest-${suffix}`, 0);

  await page.goto("/payments");
  await page.getByLabel("From account").selectOption(payer.id);
  await page.getByLabel("To account").selectOption(payee.id);
  await page.getByLabel("Amount").fill("5000");
  await page.getByRole("button", { name: "Send transfer" }).click();

  const result = page.getByRole("status").filter({ hasText: "Payment ID" });
  await expect(result).toContainText("Declined");
  await expect(result).toContainText("Insufficient funds");
});
