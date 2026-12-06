import {
  ArrowLeftRight,
  BookOpen,
  ChartLine,
  Coins,
  CreditCard,
  FileText,
  LayoutDashboard,
  ScanSearch,
  ScrollText,
  Server,
  Settings,
  ShieldCheck,
  Users,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";

export interface NavItem {
  label: string;
  to: string;
  icon: LucideIcon;
  /** Live indicator shown beside the label. */
  badge?: "risk" | "health";
}

export const NAV: { group: string; items: NavItem[] }[] = [
  {
    group: "Overview",
    items: [
      { label: "Overview", to: "/", icon: LayoutDashboard },
      { label: "Accounts", to: "/accounts", icon: Users },
    ],
  },
  {
    group: "Transactions",
    items: [
      { label: "Payments", to: "/payments", icon: CreditCard },
      { label: "Transfers", to: "/transfers", icon: ArrowLeftRight },
      { label: "Ledger", to: "/ledger", icon: BookOpen },
      { label: "Exchange", to: "/exchange", icon: Coins },
    ],
  },
  {
    group: "Analytics",
    items: [
      { label: "Risk Engine", to: "/risk", icon: ScanSearch, badge: "risk" },
      { label: "Analytics", to: "/analytics", icon: ChartLine },
      { label: "Reports", to: "/reports", icon: FileText },
    ],
  },
  {
    group: "System",
    items: [
      { label: "Infrastructure", to: "/infrastructure", icon: Server, badge: "health" },
      { label: "Event Logs", to: "/events", icon: ScrollText },
      { label: "Security", to: "/security", icon: ShieldCheck },
      { label: "Settings", to: "/settings", icon: Settings },
    ],
  },
];
