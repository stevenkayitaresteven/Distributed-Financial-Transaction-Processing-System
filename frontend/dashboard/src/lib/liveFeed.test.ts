import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { BUFFER_SIZE, LiveFeed, backoffDelay, liveUrl, staleQueryKeys } from "@/lib/liveFeed";
import type { StreamEvent } from "@/lib/types";

class FakeSocket {
  static last: FakeSocket | null = null;
  onopen: (() => void) | null = null;
  onmessage: ((message: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  closed = false;

  constructor(readonly url: string) {
    FakeSocket.last = this;
  }

  close() {
    this.closed = true;
  }
}

function event(id: string, stream = "dfps.payments", type = "payment.created"): StreamEvent {
  return {
    id,
    stream,
    event_id: `00000000-0000-0000-0000-${id.padStart(12, "0")}`,
    event_type: type,
    source: "payment-service",
    occurred_at: "2026-12-05T09:00:00Z",
    correlation_id: "req-1",
    payload: { payment_id: "p1" },
  };
}

function frame(e: StreamEvent): string {
  return JSON.stringify({ type: "event", at: "2026-12-05T09:00:00Z", event: e });
}

function makeFeed() {
  return new LiveFeed("ws://test/v1/events/live", (url) => new FakeSocket(url) as unknown as WebSocket);
}

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

describe("LiveFeed", () => {
  it("connects, and batches events newest first", () => {
    const feed = makeFeed();
    feed.start();
    expect(feed.getSnapshot().status).toBe("connecting");
    FakeSocket.last!.onopen!();
    expect(feed.getSnapshot().status).toBe("open");

    const seen: string[] = [];
    feed.onEvent((e) => seen.push(e.id));
    FakeSocket.last!.onmessage!({ data: frame(event("1")) });
    FakeSocket.last!.onmessage!({ data: frame(event("2")) });
    expect(seen).toEqual(["1", "2"]); // per-event listeners are immediate
    expect(feed.getSnapshot().events).toEqual([]); // the snapshot is batched

    vi.advanceTimersByTime(300);
    expect(feed.getSnapshot().events.map((e) => e.id)).toEqual(["2", "1"]);
    expect(feed.getSnapshot().perMinute).toBe(2);
  });

  it("keeps a bounded buffer", () => {
    const feed = makeFeed();
    for (let i = 0; i < BUFFER_SIZE + 50; i++) feed.receive(frame(event(String(i))));
    feed.flush();
    expect(feed.getSnapshot().events).toHaveLength(BUFFER_SIZE);
    expect(feed.getSnapshot().events[0]!.id).toBe(String(BUFFER_SIZE + 49));
  });

  it("ignores heartbeats and garbage", () => {
    const feed = makeFeed();
    feed.receive(JSON.stringify({ type: "heartbeat", at: "2026-12-05T09:00:00Z" }));
    feed.receive("not json");
    feed.flush();
    expect(feed.getSnapshot().events).toEqual([]);
    expect(feed.getSnapshot().lastMessageAt).not.toBeNull();
  });

  it("reconnects after an unexpected close, but not after stop()", () => {
    const feed = makeFeed();
    feed.start();
    const first = FakeSocket.last!;
    first.onclose!();
    expect(feed.getSnapshot().status).toBe("reconnecting");
    vi.advanceTimersByTime(2000);
    expect(FakeSocket.last).not.toBe(first);

    feed.stop();
    const stopped = FakeSocket.last!;
    expect(stopped.closed).toBe(true);
    stopped.onclose!();
    vi.advanceTimersByTime(30_000);
    expect(FakeSocket.last).toBe(stopped);
    expect(feed.getSnapshot().status).toBe("paused");
  });
});

describe("helpers", () => {
  it("backs off exponentially, with jitter, up to 15 s", () => {
    const middle = () => 0.5;
    expect(backoffDelay(0, middle)).toBe(1000);
    expect(backoffDelay(3, middle)).toBe(8000);
    expect(backoffDelay(10, middle)).toBe(15_000);
    expect(backoffDelay(0, () => 0)).toBe(800);
  });

  it("maps streams to the queries they make stale", () => {
    expect(staleQueryKeys(["dfps.risk"])).toEqual(["risk"]);
    expect(staleQueryKeys(["dfps.ledger", "dfps.accounts"])).toEqual([
      "accounts",
      "balances",
      "exchange", // the ledger replies to the exchange mirror: its ledger status changes
      "ledger",
      "payment",
      "statement",
    ]);
    expect(staleQueryKeys(["dfps.exchange"])).toEqual(["exchange"]);
    expect(staleQueryKeys(["dfps.unknown"])).toEqual([]);
  });

  it("uses wss behind https", () => {
    expect(liveUrl({ protocol: "https:", host: "ops.example" })).toBe("wss://ops.example/v1/events/live");
    expect(liveUrl({ protocol: "http:", host: "localhost:3000" })).toBe("ws://localhost:3000/v1/events/live");
  });
});
