/** One correlation ID's events in order: the path of a request through the services. */
import { clsx } from "clsx";
import { CircleCheck, CircleX } from "lucide-react";

import { EventName } from "@/components/domain";
import { isFailureEvent, streamMeta } from "@/lib/events";
import { formatMs, formatTime } from "@/lib/format";
import type { StreamEvent } from "@/lib/types";

export function sortAscending(events: readonly StreamEvent[]): StreamEvent[] {
  const key = (id: string) => id.split("-").map(Number) as [number, number];
  return [...events].sort((a, b) => {
    const [am, as] = key(a.id);
    const [bm, bs] = key(b.id);
    return am - bm || as - bs || a.stream.localeCompare(b.stream);
  });
}

export function JourneyTimeline({
  events,
  onSelect,
}: {
  events: readonly StreamEvent[];
  onSelect?: (event: StreamEvent) => void;
}) {
  const ordered = sortAscending(events);
  const start = ordered.length ? new Date(ordered[0]!.occurred_at).getTime() : 0;
  return (
    <ol className="relative">
      {ordered.map((event, index) => {
        const failed = isFailureEvent(event.event_type);
        const elapsed = new Date(event.occurred_at).getTime() - start;
        const last = index === ordered.length - 1;
        return (
          <li key={`${event.stream}:${event.id}`} className="relative flex gap-3 pb-4 last:pb-0">
            {!last && <span className="absolute top-5 bottom-0 left-[9px] w-px bg-line-strong" aria-hidden />}
            <span
              className={clsx(
                "relative z-10 mt-0.5 grid size-[19px] shrink-0 place-items-center rounded-full border bg-surface",
                failed ? "border-critical/50 text-critical-ink" : "border-line-strong",
              )}
              aria-hidden
            >
              {failed ? (
                <CircleX className="size-3.5" />
              ) : last ? (
                <CircleCheck className="size-3.5 text-good-ink" />
              ) : (
                <span className="size-2 rounded-full" style={{ background: streamMeta(event.stream).color }} />
              )}
            </span>
            <button
              type="button"
              disabled={!onSelect}
              onClick={() => onSelect?.(event)}
              className="-mx-2 -my-1 min-w-0 flex-1 rounded-md px-2 py-1 text-left enabled:hover:bg-raised/70"
            >
              <span className="flex items-baseline justify-between gap-3">
                <span className="min-w-0 truncate">
                  <EventName type={event.event_type} stream={event.stream} />
                </span>
                <span className="num shrink-0 text-xs text-ink-2">{index === 0 ? "start" : `+${formatMs(elapsed)}`}</span>
              </span>
              <span className="mt-0.5 block truncate text-[11px] text-ink-3">
                {event.source} · <span className="num">{formatTime(event.occurred_at, true)}</span>
              </span>
            </button>
          </li>
        );
      })}
    </ol>
  );
}
