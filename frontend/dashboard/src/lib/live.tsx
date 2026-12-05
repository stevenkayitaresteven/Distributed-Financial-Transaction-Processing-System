/**
 * React side of the live feed. One LiveFeed per tab; events invalidate exactly
 * the cached queries they make stale, so open pages refetch on their own when a
 * payment completes, with no polling.
 */
import { useQueryClient } from "@tanstack/react-query";
import { createContext, useContext, useEffect, useRef, useState, useSyncExternalStore } from "react";
import type { ReactNode } from "react";

import { LiveFeed, liveUrl, staleQueryKeys } from "@/lib/liveFeed";
import type { LiveSnapshot } from "@/lib/liveFeed";
import { useSettings } from "@/lib/settings";
import type { StreamEvent } from "@/lib/types";

const INVALIDATE_MS = 600; // coalesce bursts: one refetch per query per burst

const LiveContext = createContext<LiveFeed | null>(null);

export function LiveEventsProvider({ children }: { children: ReactNode }) {
  const [feed] = useState(() => new LiveFeed(liveUrl(window.location)));
  const queryClient = useQueryClient();
  const { liveUpdates } = useSettings();

  useEffect(() => {
    if (!liveUpdates) {
      feed.stop();
      return;
    }
    feed.start();
    return () => feed.stop();
  }, [feed, liveUpdates]);

  useEffect(() => {
    const dirty = new Set<string>();
    let timer: ReturnType<typeof setTimeout> | null = null;
    const unsubscribe = feed.onEvent((event) => {
      dirty.add(event.stream);
      timer ??= setTimeout(() => {
        timer = null;
        const keys = staleQueryKeys(dirty);
        dirty.clear();
        for (const key of keys) void queryClient.invalidateQueries({ queryKey: [key] });
      }, INVALIDATE_MS);
    });
    return () => {
      unsubscribe();
      if (timer) clearTimeout(timer);
    };
  }, [feed, queryClient]);

  return <LiveContext.Provider value={feed}>{children}</LiveContext.Provider>;
}

function useFeed(): LiveFeed {
  const feed = useContext(LiveContext);
  if (!feed) throw new Error("useLive* must be used inside <LiveEventsProvider>");
  return feed;
}

/** Connection status, the recent-event buffer (newest first) and the event rate. */
export function useLive(): LiveSnapshot {
  const feed = useFeed();
  return useSyncExternalStore(feed.subscribe, feed.getSnapshot, feed.getSnapshot);
}

/** Run `handler` for every live event (unbatched). The latest handler is always used. */
export function useLiveEvent(handler: (event: StreamEvent) => void): void {
  const feed = useFeed();
  const ref = useRef(handler);
  useEffect(() => {
    ref.current = handler;
  });
  useEffect(() => feed.onEvent((event) => ref.current(event)), [feed]);
}
