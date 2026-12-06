/**
 * Routes. Each page is its own chunk (Recharts and friends load with the first
 * page that needs them), inside the AppShell layout.
 */
import { createBrowserRouter } from "react-router";

import { AppShell } from "@/components/layout/AppShell";
import { RouteError } from "@/pages/RouteError";

export const router = createBrowserRouter([
  {
    path: "/",
    Component: AppShell,
    ErrorBoundary: RouteError,
    HydrateFallback: () => null,
    children: [
      {
        ErrorBoundary: RouteError,
        children: [
          { index: true, lazy: async () => ({ Component: (await import("@/pages/Overview")).OverviewPage }) },
          { path: "accounts", lazy: async () => ({ Component: (await import("@/pages/Accounts")).AccountsPage }) },
          {
            path: "accounts/:accountId",
            lazy: async () => ({ Component: (await import("@/pages/AccountDetail")).AccountDetailPage }),
          },
          { path: "payments", lazy: async () => ({ Component: (await import("@/pages/Payments")).PaymentsPage }) },
          {
            path: "payments/:paymentId",
            lazy: async () => ({ Component: (await import("@/pages/PaymentDetail")).PaymentDetailPage }),
          },
          { path: "transfers", lazy: async () => ({ Component: (await import("@/pages/Transfers")).TransfersPage }) },
          { path: "ledger", lazy: async () => ({ Component: (await import("@/pages/Ledger")).LedgerPage }) },
          { path: "exchange", lazy: async () => ({ Component: (await import("@/pages/Exchange")).ExchangePage }) },
          { path: "risk", lazy: async () => ({ Component: (await import("@/pages/Risk")).RiskPage }) },
          { path: "analytics", lazy: async () => ({ Component: (await import("@/pages/Analytics")).AnalyticsPage }) },
          { path: "reports", lazy: async () => ({ Component: (await import("@/pages/Reports")).ReportsPage }) },
          {
            path: "infrastructure",
            lazy: async () => ({ Component: (await import("@/pages/Infrastructure")).InfrastructurePage }),
          },
          { path: "events", lazy: async () => ({ Component: (await import("@/pages/Events")).EventsPage }) },
          { path: "security", lazy: async () => ({ Component: (await import("@/pages/Security")).SecurityPage }) },
          { path: "settings", lazy: async () => ({ Component: (await import("@/pages/Settings")).SettingsPage }) },
          { path: "*", Component: NotFound },
        ],
      },
    ],
  },
]);

function NotFound() {
  return (
    <div className="grid min-h-[50vh] place-items-center text-center">
      <div>
        <p className="label-caps">404</p>
        <h1 className="mt-2 text-xl font-semibold text-ink">No page at this address</h1>
        <p className="mt-1 text-[13px] text-ink-2">Use the sidebar, or search for an account or payment ID.</p>
      </div>
    </div>
  );
}
