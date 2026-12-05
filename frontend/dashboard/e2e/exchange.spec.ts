import { expect, test } from "./fixtures";

interface ExchangeStatus {
  configured: boolean;
  environment: string;
  reconciliation: { status: string } | null;
}

test("the exchange page explains how to connect when Binance is off, or shows the mirror", async ({ page, request }) => {
  const status = (await (await request.get("/v1/exchange/status")).json()) as ExchangeStatus;
  await page.goto("/exchange");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Exchange");
  if (!status.configured) {
    await expect(page.getByText(/Binance is off|No Binance key configured/)).toBeVisible();
    return;
  }
  // Mirrored: every asset carries a reconciliation verdict, and an operator can
  // ask for a sync. The verdict itself depends on the account: a testnet reset
  // (or restarting the in-memory fake) is a mismatch until someone rebaselines.
  await expect(page.getByText(`Binance ${status.environment}`, { exact: false }).first()).toBeVisible();
  const balances = page.getByRole("table", { name: "Exchange balances" });
  await expect(balances.getByRole("row").nth(1)).toBeVisible();
  await expect(balances.getByText(/^(Matched|Checking|Different)$/).first()).toBeVisible({ timeout: 30_000 });
  if (status.reconciliation?.status === "MISMATCH") {
    await expect(page.getByText(/Ledger and Binance disagree on/)).toBeVisible();
  }
  await page.getByRole("button", { name: "Sync now" }).click();
  await page.getByRole("radio", { name: "Sync runs" }).click();
  await expect(page.getByRole("table", { name: "Sync runs" }).getByText("api", { exact: true }).first()).toBeVisible({
    timeout: 20_000,
  });
});
