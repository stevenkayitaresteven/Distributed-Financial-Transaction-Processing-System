import { expect, test } from "./fixtures";

const PAGES = [
  { link: "Overview", heading: "Overview" },
  { link: "Accounts", heading: "Accounts" },
  { link: "Payments", heading: "Payments" },
  { link: "Transfers", heading: "Transfers" },
  { link: "Ledger", heading: "Ledger" },
  { link: "Exchange", heading: "Exchange" },
  { link: "Risk Engine", heading: "Risk Engine" },
  { link: "Analytics", heading: "Analytics" },
  { link: "Reports", heading: "Reports" },
  { link: "Infrastructure", heading: "Infrastructure" },
  { link: "Event Logs", heading: "Event Logs" },
  { link: "Security", heading: "Security" },
  { link: "Settings", heading: "Settings" },
];

test("every page in the sidebar opens without errors", async ({ page, consoleErrors }) => {
  await page.goto("/");
  const nav = page.getByRole("navigation", { name: "Main" });
  for (const { link, heading } of PAGES) {
    // A badge may follow the label (open risk alerts, platform health).
    await nav.getByRole("link", { name: new RegExp(`^${link}\\b`) }).click();
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(heading);
    // Wait for the page's data, not just its shell.
    await expect(page.locator("[aria-busy=true]")).toHaveCount(0);
  }
  expect(consoleErrors).toEqual([]);
});

test("the live event feed connects through the same origin", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTitle(/^Live event feed: live/)).toBeVisible();
});

test("the ledger balances", async ({ page }) => {
  await page.goto("/ledger");
  // exact: the case-insensitive match lowercases Σ and misses it.
  await expect(page.getByText("Σ Debit = Σ Credit", { exact: true })).toBeVisible();
});

test("the security page shows the audit logs, each an intact hash chain", async ({ page }) => {
  await page.goto("/security");
  // The sign-in log holds at least this test run's own sign-in.
  await expect(page.getByText("Sign-in log", { exact: true })).toBeVisible();
  await expect(page.getByText("Intact").first()).toBeVisible();
  await expect(page.getByText("Changed", { exact: true })).toHaveCount(0);
  await expect(page.getByRole("cell", { name: "Signed in" }).first()).toBeVisible();
});

test("an unknown route shows the not-found page", async ({ page }) => {
  await page.goto("/no-such-page");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("No page at this address");
});
