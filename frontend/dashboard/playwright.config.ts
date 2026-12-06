import { defineConfig, devices } from "@playwright/test";

import { AUTH_FILE } from "./e2e/owner";

/**
 * End-to-end checks against a running stack: by default the dashboard container
 * from `make up` (http://localhost:3000). Point DFTPS_DASHBOARD_URL elsewhere to
 * test the Vite dev server instead (http://localhost:5173).
 *
 * DFTPS answers only its owner: the "setup" project signs in once with
 * DFTPS_OWNER_PASSWORD and DFTPS_OWNER_TOTP_SECRET (see e2e/owner.ts), and the
 * tests reuse that session.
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
  projects: [
    { name: "setup", testMatch: /auth\.setup\.ts/ },
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 }, storageState: AUTH_FILE },
      dependencies: ["setup"],
    },
  ],
});
