import { describe, expect, it } from "vitest";

import { applyEvents, elapsed, median, stageLatencies } from "./pipeline";
import type { StreamEvent } from "./types";

let seq = 0;
function event(type: string, stream: string, ms: number, payload: Record<string, unknown>): StreamEvent {
  seq += 1;
  return {
    id: `${1_700_000_000_000 + ms}-${seq}`,
    stream,
    event_id: `e${seq}`,
    event_type: type,
    source: "test",
    occurred_at: new Date(1_700_000_000_000 + ms).toISOString(),
    correlation_id: "c1",
    payload,
  };
}

const base = { payment_id: "p1", kind: "TRANSFER", source_account_id: "a", destination_account_id: "b", amount: 500, currency: "KRW" };

describe("applyEvents", () => {
  const created = event("payment.created", "dfps.payments", 0, base);
  const risk = event("risk.assessed", "dfps.risk", 4, { payment_id: "p1", score: 0.6, level: "MEDIUM" });
  const posted = event("ledger.transaction.posted", "dfps.ledger", 9, { payment_id: "p1" });
  const completed = event("payment.completed", "dfps.payments", 15, base);
  const payer = event("notification.sent", "dfps.notifications", 21, { payment_id: "p1" });
  const payee = event("notification.sent", "dfps.notifications", 25, { payment_id: "p1" });

  it("follows a payment through every stage, in any arrival order", () => {
    const tracks = applyEvents(new Map(), [payee, completed, risk, created, posted, payer]);
    // risk is off the critical path: a late score does not stretch the total
    const track = tracks.get("p1")!;
    expect(Object.keys(track.stages).sort()).toEqual(["created", "ledger", "notified", "risk", "settled"]);
    expect(track.outcome).toBe("COMPLETED");
    expect(track.risk).toEqual({ score: 0.6, level: "MEDIUM" });
    expect(track.stages.notified!.at - track.stages.created!.at).toBe(21); // the first notification
    expect(elapsed(track)).toBe(21); // created -> first notification
    expect(track.amount).toBe(500);
  });

  it("measures the critical path, not a late risk score", () => {
    const lateRisk = event("risk.assessed", "dfps.risk", 60_000, { payment_id: "p9", score: 0, level: "LOW" });
    const c = event("payment.created", "dfps.payments", 0, { ...base, payment_id: "p9" });
    const s = event("payment.completed", "dfps.payments", 30, { ...base, payment_id: "p9" });
    expect(elapsed(applyEvents(new Map(), [c, s, lateRisk]).get("p9")!)).toBe(30);
  });

  it("ignores duplicates and returns the same map when nothing changed", () => {
    const once = applyEvents(new Map(), [created, risk]);
    expect(applyEvents(once, [created, risk])).toBe(once);
  });

  it("marks declines as failed with the reason", () => {
    const declined = event("payment.declined", "dfps.payments", 12, { ...base, payment_id: "p2", reason: "INSUFFICIENT_FUNDS" });
    const rejected = event("ledger.transaction.rejected", "dfps.ledger", 8, { payment_id: "p2" });
    const track = applyEvents(new Map(), [rejected, declined]).get("p2")!;
    expect(track.outcome).toBe("DECLINED");
    expect(track.reason).toBe("INSUFFICIENT_FUNDS");
    expect(track.stages.ledger!.failed).toBe(true);
    expect(track.stages.settled!.failed).toBe(true);
  });

  it("skips events that are not about a payment", () => {
    const opened = event("account.opened", "dfps.accounts", 0, { account_id: "a" });
    const empty = new Map();
    expect(applyEvents(empty, [opened])).toBe(empty);
  });

  it("keeps only the newest tracks", () => {
    const many = Array.from({ length: 5 }, (_, i) => event("payment.created", "dfps.payments", i * 10, { ...base, payment_id: `q${i}` }));
    const tracks = applyEvents(new Map(), many, 3);
    expect([...tracks.keys()].sort()).toEqual(["q2", "q3", "q4"]);
  });
});

describe("latency helpers", () => {
  it("takes medians", () => {
    expect(median([])).toBeNull();
    expect(median([5, 1, 3])).toBe(3);
    expect(median([4, 1, 3, 2])).toBe(2.5);
  });

  it("computes median time to each stage", () => {
    const a = event("payment.created", "dfps.payments", 0, { ...base, payment_id: "m1" });
    const b = event("risk.assessed", "dfps.risk", 10, { payment_id: "m1", score: 0, level: "LOW" });
    const c = event("payment.created", "dfps.payments", 100, { ...base, payment_id: "m2" });
    const d = event("risk.assessed", "dfps.risk", 130, { payment_id: "m2", score: 0, level: "LOW" });
    const latencies = stageLatencies(applyEvents(new Map(), [a, b, c, d]).values());
    expect(latencies.created).toBe(0);
    expect(latencies.risk).toBe(20);
    expect(latencies.ledger).toBeNull();
  });
});
