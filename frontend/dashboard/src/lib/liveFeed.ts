/**
 * The live event feed: one WebSocket to the gateway's /v1/events/live, shared by
 * every page. Framework-free so it can be unit tested; React binds to it in
 * live.tsx through useSyncExternalStore.
 */
import type { LiveMessage, StreamEvent } from "@/lib/types";

export type LiveStatus = "connecting" | "open" | "reconnecting" | "paused";

export interface LiveSnapshot {
  status: LiveStatus;
  /** Newest first, at most BUFFER_SIZE. */
  events: readonly StreamEvent[];
  /** Events received in the last 60 seconds. */
  perMinute: number;
  lastMessageAt: number | null;
  connectedSince: number | null;
}

export const BUFFER_SIZE = 200;
const FLUSH_MS = 250; // re-render at most 4x a second, however busy the bus is
const MAX_BACKOFF_MS = 15_000;

/** Which cached queries an event on each stream makes stale. */
export const STREAM_QUERY_KEYS: Record<string, readonly string[]> = {
  "dfps.accounts": ["accounts", "balances"],
  "dfps.payments": ["payments", "payment", "stats", "balances"],
  "dfps.risk": ["risk"],
  "dfps.ledger": ["ledger", "balances", "statement", "payment", "exchange"],
  "dfps.notifications": ["notifications"],
  "dfps.exchange": ["exchange"],
};

export function staleQueryKeys(streams: Iterable<string>): string[] {
  const keys = new Set<string>();
  for (const stream of streams) for (const key of STREAM_QUERY_KEYS[stream] ?? []) keys.add(key);
  return [...keys].sort();
}

/** Exponential backoff with jitter: 1 s, 2 s, 4 s ... capped at 15 s. */
export function backoffDelay(attempt: number, random: () => number = Math.random): number {
  const base = Math.min(MAX_BACKOFF_MS, 1000 * 2 ** Math.max(0, attempt));
  return Math.round(base * (0.8 + 0.4 * random()));
}

export function liveUrl(location: Pick<Location, "protocol" | "host">): string {
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  return `${scheme}://${location.host}/v1/events/live`;
}

type Listener = () => void;
type EventListener = (event: StreamEvent) => void;

export class LiveFeed {
  private socket: WebSocket | null = null;
  private attempt = 0;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private flushTimer: ReturnType<typeof setTimeout> | null = null;
  private pending: StreamEvent[] = [];
  private receivedAt: number[] = [];
  private listeners = new Set<Listener>();
  private eventListeners = new Set<EventListener>();
  private snapshot: LiveSnapshot = {
    status: "paused",
    events: [],
    perMinute: 0,
    lastMessageAt: null,
    connectedSince: null,
  };
  private readonly url: string;
  private readonly createSocket: (url: string) => WebSocket;

  constructor(url: string, createSocket: (url: string) => WebSocket = (u) => new WebSocket(u)) {
    this.url = url;
    this.createSocket = createSocket;
  }

  getSnapshot = (): LiveSnapshot => this.snapshot;

  subscribe = (listener: Listener): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  /** Called for every event as it arrives (not batched): pipeline trackers, toasts. */
  onEvent(listener: EventListener): () => void {
    this.eventListeners.add(listener);
    return () => this.eventListeners.delete(listener);
  }

  start(): void {
    if (this.socket || this.reconnectTimer) return;
    this.update({ status: "connecting" });
    this.connect();
  }

  stop(): void {
    if (this.reconnectTimer) clearTimeout(this.reconnectTimer);
    this.reconnectTimer = null;
    const socket = this.socket;
    this.socket = null;
    socket?.close(1000, "paused");
    this.update({ status: "paused", connectedSince: null });
  }

  private connect(): void {
    const socket = this.createSocket(this.url);
    this.socket = socket;
    socket.onopen = () => {
      this.attempt = 0;
      this.update({ status: "open", connectedSince: Date.now() });
    };
    socket.onmessage = (message) => this.receive(message.data);
    socket.onclose = () => {
      if (this.socket !== socket) return; // stopped on purpose
      this.socket = null;
      this.update({ status: "reconnecting", connectedSince: null });
      const delay = backoffDelay(this.attempt++);
      this.reconnectTimer = setTimeout(() => {
        this.reconnectTimer = null;
        this.connect();
      }, delay);
    };
  }

  /** Exposed for tests: feed a raw frame as if the socket had received it. */
  receive(raw: unknown): void {
    let message: LiveMessage;
    try {
      message = JSON.parse(String(raw)) as LiveMessage;
    } catch {
      return;
    }
    const now = Date.now();
    this.snapshot = { ...this.snapshot, lastMessageAt: now };
    if (message.type !== "event") {
      this.scheduleFlush();
      return;
    }
    this.receivedAt.push(now);
    this.pending.push(message.event);
    for (const listener of this.eventListeners) listener(message.event);
    this.scheduleFlush();
  }

  private scheduleFlush(): void {
    if (this.flushTimer) return;
    this.flushTimer = setTimeout(() => {
      this.flushTimer = null;
      this.flush();
    }, FLUSH_MS);
  }

  flush(): void {
    const cutoff = Date.now() - 60_000;
    while (this.receivedAt.length && (this.receivedAt[0] ?? 0) < cutoff) this.receivedAt.shift();
    const fresh = this.pending.reverse();
    this.pending = [];
    this.update({
      events: fresh.length ? [...fresh, ...this.snapshot.events].slice(0, BUFFER_SIZE) : this.snapshot.events,
      perMinute: this.receivedAt.length,
    });
  }

  private update(patch: Partial<LiveSnapshot>): void {
    this.snapshot = { ...this.snapshot, ...patch };
    for (const listener of this.listeners) listener();
  }
}
