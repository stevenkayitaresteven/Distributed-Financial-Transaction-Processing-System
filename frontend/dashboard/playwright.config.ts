import { defineConfig, devices } from "@playwright/test";

/**
 * End-to-end checks against a running stack: by default the dashboard container
 * from `make up` (http://localhost:3000). Point DFTPS_DASHBOARD_URL elsewhere to
 * test the Vite dev server instead (http://localhost:5173).
 */
export default defineConfig({
  testDir: "e2e",
  timeout: 30_000,
  expect: { timeout: 10_000 },
  fullyParallel: false, // the tests share one stack and its live event feed
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: process.env.DFTPS_DASHBOARD_URL ?? "http://localhost:3000",
    trace: "retain-on-first-failure",
    screenshot: "only-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } } }],
});
