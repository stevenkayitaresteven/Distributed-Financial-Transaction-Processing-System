/** Roll-ups of the payment-stats endpoint that several pages share. */
import type { Currency, PaymentStatus, SeriesPoint, StatusTotal } from "@/lib/types";

export interface StatusRollup {
  payments: number;
  completed: number;
  declined: number;
  pending: number;
  /** completed / (completed + declined): decided payments only. */
  successRate: number | null;
  /** Completed amount per currency, minor units. */
  completedAmount: Partial<Record<Currency, number>>;
  /** Declined amount per currency, minor units. */
  declinedAmount: Partial<Record<Currency, number>>;
}

export function rollup(totals: readonly StatusTotal[]): StatusRollup {
  const counts: Record<PaymentStatus, number> = { COMPLETED: 0, DECLINED: 0, PENDING: 0 };
  const completedAmount: Partial<Record<Currency, number>> = {};
  const declinedAmount: Partial<Record<Currency, number>> = {};
  for (const row of totals) {
    counts[row.status] += row.payments;
    if (row.status === "COMPLETED") completedAmount[row.currency] = (completedAmount[row.currency] ?? 0) + row.amount;
    if (row.status === "DECLINED") declinedAmount[row.currency] = (declinedAmount[row.currency] ?? 0) + row.amount;
  }
  const decided = counts.COMPLETED + counts.DECLINED;
  return {
    payments: counts.COMPLETED + counts.DECLINED + counts.PENDING,
    completed: counts.COMPLETED,
    declined: counts.DECLINED,
    pending: counts.PENDING,
    successRate: decided ? counts.COMPLETED / decided : null,
    completedAmount,
    declinedAmount,
  };
}

/** Currencies that actually moved, the preferred one first. */
export function currenciesIn(amounts: Partial<Record<Currency, number>>, preferred: Currency): Currency[] {
  const present = (Object.keys(amounts) as Currency[]).filter((c) => (amounts[c] ?? 0) !== 0);
  return [preferred, ...present.filter((c) => c !== preferred).sort()].filter(
    (c, i, all) => all.indexOf(c) === i && (c === preferred || present.includes(c)),
  );
}

/** Compare the second half of a series with the first: a rough "trend" for tiles. */
export function halfOverHalf(series: readonly SeriesPoint[], pick: (p: SeriesPoint) => number): number | null {
  if (series.length < 4) return null;
  const mid = Math.floor(series.length / 2);
  const sum = (points: readonly SeriesPoint[]) => points.reduce((acc, p) => acc + pick(p), 0);
  const before = sum(series.slice(0, mid));
  const after = sum(series.slice(mid));
  if (before === 0) return null;
  return ((after - before) / before) * 100;
}
