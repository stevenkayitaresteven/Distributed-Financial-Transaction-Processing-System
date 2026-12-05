/** Event vocabulary for the UI: business names, stages and which stream carries what. */
import { CHART } from "@/components/charts/theme";
import type { StreamEvent } from "@/lib/types";

/** "payment.created" -> "PAYMENT_CREATED", the names operators use. */
const NAMES: Record<string, string> = {
  "account.opened": "ACCOUNT_OPENED",
  "payment.created": "PAYMENT_CREATED",
  "risk.assessed": "RISK_ASSESSED",
  "ledger.transaction.posted": "LEDGER_POSTED",
  "ledger.transaction.rejected": "LEDGER_REJECTED",
  "payment.completed": "PAYMENT_COMPLETED",
  "payment.declined": "PAYMENT_DECLINED",
  "notification.sent": "NOTIFICATION_SENT",
  "exchange.opening_balance.recorded": "EXCHANGE_OPENING",
  "exchange.trade.executed": "EXCHANGE_TRADE",
  "exchange.deposit.credited": "EXCHANGE_DEPOSIT",
  "exchange.withdrawal.completed": "EXCHANGE_WITHDRAWAL",
  "exchange.connection.changed": "EXCHANGE_CONNECTION",
  "exchange.reconciliation.changed": "EXCHANGE_RECONCILIATION",
  "ledger.external.posted": "LEDGER_EXTERNAL_POSTED",
};

export const EVENT_TYPES = Object.keys(NAMES);

export function eventName(type: string): string {
  return NAMES[type] ?? type.replace(/[.\-]/g, "_").toUpperCase();
}

/** Streams in pipeline order, each with its fixed categorical color slot. */
export const STREAM_META: Record<string, { label: string; color: string; order: number }> = {
  "dfps.accounts": { label: "Accounts", color: CHART.series[6], order: 0 },
  "dfps.payments": { label: "Payments", color: CHART.series[0], order: 1 },
  "dfps.risk": { label: "Risk", color: CHART.series[1], order: 2 },
  "dfps.ledger": { label: "Ledger", color: CHART.series[2], order: 3 },
  "dfps.notifications": { label: "Notifications", color: CHART.series[4], order: 4 },
  "dfps.exchange": { label: "Exchange", color: CHART.series[3], order: 5 },
  "dfps.diagnostics": { label: "Diagnostics", color: CHART.ink3, order: 6 },
};

export function streamMeta(stream: string) {
  return STREAM_META[stream] ?? { label: stream.replace(/^dfps\./, ""), color: CHART.ink3, order: 9 };
}

/** The life of one payment on the bus, in the order it happens. */
export const PAYMENT_STAGES = [
  { key: "created", label: "Created", types: ["payment.created"], service: "payment-service" },
  { key: "risk", label: "Risk scored", types: ["risk.assessed"], service: "risk-service" },
  {
    key: "ledger",
    label: "Ledger",
    types: ["ledger.transaction.posted", "ledger.transaction.rejected"],
    service: "ledger-service",
  },
  { key: "settled", label: "Settled", types: ["payment.completed", "payment.declined"], service: "payment-service" },
  { key: "notified", label: "Notified", types: ["notification.sent"], service: "notification-service" },
] as const;

export type StageKey = (typeof PAYMENT_STAGES)[number]["key"];

export function stageOf(type: string): StageKey | null {
  return PAYMENT_STAGES.find((stage) => (stage.types as readonly string[]).includes(type))?.key ?? null;
}

/** Whether an event ended badly (declined, rejected), for icon + color. */
export function isFailureEvent(type: string): boolean {
  return type === "payment.declined" || type === "ledger.transaction.rejected";
}

/** The payment an event is about, when there is one. */
export function paymentIdOf(event: StreamEvent): string | null {
  const id = event.payload.payment_id;
  return typeof id === "string" ? id : null;
}

/** A one-line description of an event's payload. */
export function eventSummary(event: StreamEvent): string {
  const p = event.payload;
  const parts: string[] = [];
  for (const key of ["kind", "status", "level", "reason", "owner_name"] as const) {
    const value = p[key];
    if (typeof value === "string") parts.push(value);
  }
  if (typeof p.score === "number") parts.push(`score ${p.score.toFixed(2)}`);
  return parts.join(" · ");
}
