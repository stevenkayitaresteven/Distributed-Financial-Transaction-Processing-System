/**
 * Follow payments through the pipeline from bus events alone: created ->
 * risk scored -> ledger -> settled -> notified. Pure, so it can be tested and
 * fed from both the event log (history) and the live feed.
 */
import { PAYMENT_STAGES, paymentIdOf, stageOf } from "@/lib/events";
import type { StageKey } from "@/lib/events";
import type { Currency, PaymentKind, RiskLevel, StreamEvent } from "@/lib/types";

export interface StageMark {
  at: number; // epoch ms
  type: string;
  failed: boolean;
}

export interface Track {
  paymentId: string;
  kind: PaymentKind | null;
  from: string | null;
  to: string | null;
  amount: number | null;
  currency: Currency | null;
  correlationId: string | null;
  stages: Partial<Record<StageKey, StageMark>>;
  outcome: "COMPLETED" | "DECLINED" | null;
  reason: string | null;
  risk: { score: number; level: RiskLevel } | null;
  /** Event IDs already applied, so history and live overlap harmlessly. */
  seen: string[];
}

export type Tracks = ReadonlyMap<string, Track>;

const FAILED = new Set(["payment.declined", "ledger.transaction.rejected"]);

function emptyTrack(paymentId: string): Track {
  return {
    paymentId,
    kind: null,
    from: null,
    to: null,
    amount: null,
    currency: null,
    correlationId: null,
    stages: {},
    outcome: null,
    reason: null,
    risk: null,
    seen: [],
  };
}

/** Apply events (any order, duplicates allowed); returns a new map when anything changed. */
export function applyEvents(tracks: Tracks, events: readonly StreamEvent[], keep = 300): Tracks {
  let next: Map<string, Track> | null = null;
  for (const event of events) {
    const paymentId = paymentIdOf(event);
    const stage = stageOf(event.event_type);
    if (!paymentId || !stage) continue;
    const current = (next ?? tracks).get(paymentId) ?? emptyTrack(paymentId);
    const key = `${event.stream}:${event.id}`;
    if (current.seen.includes(key)) continue;

    const p = event.payload;
    const at = new Date(event.occurred_at).getTime();
    const track: Track = { ...current, stages: { ...current.stages }, seen: [...current.seen, key] };
    const existing = track.stages[stage];
    // Two notifications per transfer (payer, payee): the stage is reached at the first.
    if (!existing || at < existing.at) track.stages[stage] = { at, type: event.event_type, failed: FAILED.has(event.event_type) };

    if (typeof p.kind === "string" && (p.kind === "TRANSFER" || p.kind === "DEPOSIT")) track.kind = p.kind;
    if (event.event_type.startsWith("payment.")) {
      track.from = typeof p.source_account_id === "string" ? p.source_account_id : null;
      if (typeof p.destination_account_id === "string") track.to = p.destination_account_id;
      if (typeof p.amount === "number") track.amount = p.amount;
      if (typeof p.currency === "string") track.currency = p.currency as Currency;
    }
    if (event.event_type === "payment.completed") track.outcome = "COMPLETED";
    if (event.event_type === "payment.declined") {
      track.outcome = "DECLINED";
      track.reason = typeof p.reason === "string" ? p.reason : null;
    }
    if (event.event_type === "risk.assessed" && typeof p.score === "number" && typeof p.level === "string") {
      track.risk = { score: p.score, level: p.level as RiskLevel };
    }
    track.correlationId ??= event.correlation_id;

    next ??= new Map(tracks);
    next.set(paymentId, track);
  }
  if (!next) return tracks;
  if (next.size > keep) {
    const newest = [...next.values()].sort((a, b) => startedAt(b) - startedAt(a)).slice(0, keep);
    return new Map(newest.map((t) => [t.paymentId, t]));
  }
  return next;
}

export function startedAt(track: Track): number {
  return track.stages.created?.at ?? Math.min(...Object.values(track.stages).map((s) => s.at));
}

/**
 * Time along the payment's critical path: created -> settled -> notified. Risk
 * scoring runs beside it (shadow mode) and is not part of it.
 */
export function elapsed(track: Track): number | null {
  const created = track.stages.created?.at;
  if (created === undefined) return null;
  const end = track.stages.notified ?? track.stages.settled ?? track.stages.ledger ?? track.stages.created;
  return end!.at - created;
}

export function median(values: readonly number[]): number | null {
  if (!values.length) return null;
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[mid]! : (sorted[mid - 1]! + sorted[mid]!) / 2;
}

/** Median time from "created" to each later stage, over tracks that reached it. */
export function stageLatencies(tracks: Iterable<Track>): Record<StageKey, number | null> {
  const samples: Record<string, number[]> = {};
  for (const track of tracks) {
    const created = track.stages.created?.at;
    if (created === undefined) continue;
    for (const stage of PAYMENT_STAGES) {
      const mark = track.stages[stage.key];
      if (mark) (samples[stage.key] ??= []).push(mark.at - created);
    }
  }
  return Object.fromEntries(PAYMENT_STAGES.map((s) => [s.key, median(samples[s.key] ?? [])])) as Record<StageKey, number | null>;
}
