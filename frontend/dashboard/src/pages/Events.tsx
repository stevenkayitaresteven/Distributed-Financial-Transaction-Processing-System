import { clsx } from "clsx";
import { Pause, Play, Route, ScrollText, X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router";

import { EventName, StreamTag } from "@/components/domain";
import { JourneyTimeline, sortAscending } from "@/components/Journey";
import { Card, DescriptionList, PageHeader } from "@/components/ui/Card";
import { Button, IdChip, Select } from "@/components/ui/controls";
import { Drawer } from "@/components/ui/Drawer";
import { EmptyState, ErrorState, LoadingBlock } from "@/components/ui/feedback";
import { api } from "@/lib/api";
import { EVENT_TYPES, eventName, eventSummary, paymentIdOf, STREAM_META } from "@/lib/events";
import { formatDateTime, formatTime, streamIdTime } from "@/lib/format";
import { useTitle, useUrlPatch, useUrlState } from "@/lib/hooks";
import { useLive } from "@/lib/live";
import { useEvents } from "@/lib/queries";
import type { StreamEvent, StreamName } from "@/lib/types";

const STREAMS: StreamName[] = ["accounts", "payments", "risk", "ledger", "notifications", "diagnostics"];
type IdField = "correlation_id" | "payment_id" | "account_id";

const keyOf = (e: StreamEvent) => `${e.stream}:${e.id}`;

function compareDesc(a: StreamEvent, b: StreamEvent): number {
  const [am = 0, as = 0] = a.id.split("-").map(Number);
  const [bm = 0, bs = 0] = b.id.split("-").map(Number);
  return bm - am || bs - as || b.stream.localeCompare(a.stream);
}

export function EventsPage() {
  useTitle("Event Logs");
  const [streamText, setStreamText] = useUrlState<string>("stream", "");
  const [eventType, setEventType] = useUrlState<string>("event_type", "");
  const [correlationId] = useUrlState<string>("correlation_id", "");
  const [paymentId] = useUrlState<string>("payment_id", "");
  const [accountId] = useUrlState<string>("account_id", "");
  const patchUrl = useUrlPatch();
  const followCorrelation = (id: string) => patchUrl({ correlation_id: id, payment_id: "", account_id: "" });
  const [following, setFollowing] = useState(true);
  const [selected, setSelected] = useState<StreamEvent | null>(null);

  const streams = useMemo(() => (streamText ? (streamText.split(",") as StreamName[]) : []), [streamText]);
  const filters = useMemo(
    () => ({
      stream: streams.length ? streams : undefined,
      event_type: eventType ? [eventType] : undefined,
      correlation_id: correlationId || undefined,
      payment_id: paymentId || undefined,
      account_id: accountId || undefined,
    }),
    [streams, eventType, correlationId, paymentId, accountId],
  );
  const filterKey = JSON.stringify(filters);

  const first = useEvents({ ...filters, limit: 100 });
  // Older pages, fetched on demand and kept until the filters change.
  const [older, setOlder] = useState<{ items: StreamEvent[]; cursor: string | null; loading: boolean; error: unknown }>({
    items: [],
    cursor: null,
    loading: false,
    error: null,
  });
  useEffect(() => setOlder({ items: [], cursor: null, loading: false, error: null }), [filterKey]);
  const cursor = older.items.length ? older.cursor : (first.data?.next_before ?? null);

  const loadOlder = async () => {
    if (!cursor) return;
    setOlder((o) => ({ ...o, loading: true, error: null }));
    try {
      const page = await api.events({ ...filters, before: cursor, limit: 100 });
      setOlder((o) => ({ items: [...o.items, ...page.items], cursor: page.next_before, loading: false, error: null }));
    } catch (error) {
      setOlder((o) => ({ ...o, loading: false, error }));
    }
  };

  // Live events matching the filters go on top while following.
  const live = useLive();
  const liveMatches = useMemo(
    () => (following ? live.events.filter((e) => matches(e, filters)) : []),
    [following, live.events, filters],
  );

  const rows = useMemo(() => {
    const seen = new Set<string>();
    const all: StreamEvent[] = [];
    for (const e of [...liveMatches, ...(first.data?.items ?? []), ...older.items]) {
      const key = keyOf(e);
      if (seen.has(key)) continue;
      seen.add(key);
      all.push(e);
    }
    return all.sort(compareDesc);
  }, [liveMatches, first.data, older.items]);

  const active = streams.length + (eventType ? 1 : 0) + (correlationId ? 1 : 0) + (paymentId ? 1 : 0) + (accountId ? 1 : 0);

  return (
    <>
      <PageHeader
        icon={<ScrollText className="size-5" />}
        title="Event Logs"
        description="Every event on the Redis Streams bus, newest first. Follow a correlation ID to see one request cross every service."
        actions={
          <Button
            variant={following ? "secondary" : "primary"}
            icon={following ? Pause : Play}
            onClick={() => setFollowing((f) => !f)}
            title={following ? "Stop adding live events to the list" : "Add live events to the top of the list"}
          >
            {following ? "Pause live" : "Follow live"}
          </Button>
        }
      />
      <Card bodyClassName="p-4">
        <div className="flex flex-wrap items-end gap-3">
          <fieldset className="min-w-0">
            <legend className="mb-1.5 text-xs font-medium text-ink-2">Streams</legend>
            <div className="flex flex-wrap gap-1.5">
              {STREAMS.map((name) => {
                const on = streams.includes(name);
                const meta = STREAM_META[`dfps.${name}`]!;
                return (
                  <button
                    key={name}
                    type="button"
                    aria-pressed={on}
                    onClick={() => setStreamText((on ? streams.filter((s) => s !== name) : [...streams, name]).join(","))}
                    className={clsx(
                      "inline-flex h-8 items-center gap-1.5 rounded-full border px-3 text-xs font-medium transition-colors",
                      on ? "border-accent/50 bg-accent/12 text-ink" : "border-line-strong text-ink-2 hover:border-ink-3 hover:text-ink",
                    )}
                  >
                    <span className="size-2 rounded-full" style={{ background: meta.color }} aria-hidden />
                    {meta.label}
                  </button>
                );
              })}
            </div>
          </fieldset>
          <div className="w-56">
            <label htmlFor="event-type" className="mb-1.5 block text-xs font-medium text-ink-2">
              Event type
            </label>
            <Select id="event-type" value={eventType} onChange={(e) => setEventType(e.target.value)} className="h-8 text-[13px]">
              <option value="">All types</option>
              {EVENT_TYPES.map((t) => (
                <option key={t} value={t}>
                  {eventName(t)}
                </option>
              ))}
            </Select>
          </div>
          <IdFilter
            values={{ correlation_id: correlationId, payment_id: paymentId, account_id: accountId }}
            onApply={(field, value) =>
              patchUrl({
                correlation_id: field === "correlation_id" ? value : "",
                payment_id: field === "payment_id" ? value : "",
                account_id: field === "account_id" ? value : "",
              })
            }
          />
          {active > 0 && (
            <Button
              size="sm"
              variant="ghost"
              icon={X}
              onClick={() => patchUrl({ stream: "", event_type: "", correlation_id: "", payment_id: "", account_id: "" })}
            >
              Clear {active} filter{active > 1 ? "s" : ""}
            </Button>
          )}
        </div>
      </Card>

      {correlationId && rows.length > 0 && (
        <Card
          className="mt-4"
          title={
            <span className="inline-flex items-center gap-2">
              <Route className="size-4 text-accent" aria-hidden /> Journey of correlation {correlationId.slice(0, 12)}…
            </span>
          }
          subtitle={`${rows.length} events, ${sortAscending(rows)[0]!.source} → ${sortAscending(rows).at(-1)!.source}`}
          actions={
            paymentIdOf(rows[0]!) && (
              <Link to={`/payments/${paymentIdOf(rows[0]!)}`} className="text-xs text-link hover:underline">
                Payment
              </Link>
            )
          }
        >
          <JourneyTimeline events={rows} onSelect={setSelected} />
        </Card>
      )}

      <Card
        className="mt-4"
        title="Events"
        subtitle={
          following && live.status === "open"
            ? `Following live · ${live.perMinute} events in the last minute`
            : following
              ? `Live feed ${live.status}`
              : "Paused: showing a snapshot"
        }
        bodyClassName="p-0"
      >
        {first.isPending ? (
          <LoadingBlock rows={12} />
        ) : !first.data ? (
          <ErrorState error={first.error} onRetry={() => void first.refetch()} />
        ) : !rows.length ? (
          <EmptyState icon={ScrollText} title="No events match">
            Streams keep the most recent events only; older ones are trimmed.
          </EmptyState>
        ) : (
          <>
            <div className={clsx("relative overflow-x-auto", first.isPlaceholderData && "opacity-60")}>
              <table className="w-full text-[13px]">
                <caption className="sr-only">Events</caption>
                <thead>
                  <tr className="border-b border-line text-[11px] font-semibold tracking-wide whitespace-nowrap text-ink-3 uppercase">
                    <th scope="col" className="px-4 py-2.5 text-left">Time</th>
                    <th scope="col" className="px-4 py-2.5 text-left">Event</th>
                    <th scope="col" className="hidden px-4 py-2.5 text-left md:table-cell">Stream</th>
                    <th scope="col" className="hidden px-4 py-2.5 text-left xl:table-cell">Source</th>
                    <th scope="col" className="px-4 py-2.5 text-left">Payment</th>
                    <th scope="col" className="hidden px-4 py-2.5 text-left lg:table-cell">Correlation</th>
                    <th scope="col" className="hidden px-4 py-2.5 text-left 2xl:table-cell">Details</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((event) => {
                    const pid = paymentIdOf(event);
                    return (
                      <tr
                        key={keyOf(event)}
                        tabIndex={0}
                        onClick={() => setSelected(event)}
                        onKeyDown={(e) => e.key === "Enter" && setSelected(event)}
                        className="cursor-pointer border-b border-line/60 last:border-0 hover:bg-raised/70"
                      >
                        <td className="num px-4 py-2 text-xs whitespace-nowrap text-ink-2" title={formatDateTime(event.occurred_at)}>
                          {formatTime(event.occurred_at, true)}
                        </td>
                        <td className="px-4 py-2">
                          <EventName type={event.event_type} stream={event.stream} />
                        </td>
                        <td className="hidden px-4 py-2 md:table-cell">
                          <StreamTag stream={event.stream} />
                        </td>
                        <td className="hidden px-4 py-2 text-xs text-ink-2 xl:table-cell">{event.source}</td>
                        <td className="px-4 py-2">{pid ? <IdChip id={pid} to={`/payments/${pid}`} /> : <span className="text-ink-3">—</span>}</td>
                        <td className="hidden px-4 py-2 lg:table-cell">
                          {event.correlation_id ? (
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                followCorrelation(event.correlation_id!);
                              }}
                              className="font-mono text-[12px] text-link hover:underline"
                              title={`Follow ${event.correlation_id}`}
                            >
                              {event.correlation_id.slice(0, 10)}
                            </button>
                          ) : (
                            <span className="text-ink-3">—</span>
                          )}
                        </td>
                        <td className="hidden max-w-xs truncate px-4 py-2 text-xs text-ink-3 2xl:table-cell">{eventSummary(event)}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <div className="flex items-center justify-between gap-3 border-t border-line px-4 py-2.5 text-xs text-ink-3">
              <span>
                {rows.length} events
                {rows.length > 0 && ` · back to ${formatDateTime(streamIdTime(rows.at(-1)!.id).toISOString())}`}
              </span>
              {older.error ? <span className="text-critical-ink">Could not load older events</span> : null}
              <Button size="sm" disabled={!cursor} loading={older.loading} onClick={() => void loadOlder()}>
                {cursor ? "Load older" : "No older events"}
              </Button>
            </div>
          </>
        )}
      </Card>
      <EventDrawer
        event={selected}
        onClose={() => setSelected(null)}
        onFollow={(id) => {
          setSelected(null);
          followCorrelation(id);
        }}
      />
    </>
  );
}

/** One ID filter at a time: correlation, payment or account. */
function IdFilter({
  values,
  onApply,
}: {
  values: Record<IdField, string>;
  onApply: (field: IdField, value: string) => void;
}) {
  const current = (Object.keys(values) as IdField[]).find((k) => values[k]) ?? "correlation_id";
  const [field, setField] = useState<IdField>(current);
  const currentValue = values[current];
  const [text, setText] = useState(currentValue);
  // Follow the URL (e.g. "Follow correlation" elsewhere), not every re-render.
  useEffect(() => {
    setField(current);
    setText(currentValue);
  }, [current, currentValue]);
  return (
    <form
      className="flex flex-wrap items-end gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        onApply(field, text.trim());
      }}
    >
      <div>
        <label htmlFor="id-field" className="mb-1.5 block text-xs font-medium text-ink-2">
          Find by
        </label>
        <Select id="id-field" value={field} onChange={(e) => setField(e.target.value as IdField)} className="h-8 w-40 text-[13px]">
          <option value="correlation_id">Correlation ID</option>
          <option value="payment_id">Payment ID</option>
          <option value="account_id">Account ID</option>
        </Select>
      </div>
      <input
        aria-label="ID"
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder="Paste an ID, press Enter"
        className="input h-8 w-full font-mono text-[12px] sm:w-72"
      />
    </form>
  );
}

function matches(
  event: StreamEvent,
  f: { stream?: StreamName[]; event_type?: string[]; correlation_id?: string; payment_id?: string; account_id?: string },
): boolean {
  if (f.stream && !f.stream.some((s) => event.stream === `dfps.${s}`)) return false;
  if (f.event_type && !f.event_type.includes(event.event_type)) return false;
  if (f.correlation_id && event.correlation_id !== f.correlation_id) return false;
  if (f.payment_id && paymentIdOf(event) !== f.payment_id) return false;
  if (f.account_id && !JSON.stringify(event.payload).includes(f.account_id)) return false;
  return true;
}

function EventDrawer({
  event,
  onClose,
  onFollow,
}: {
  event: StreamEvent | null;
  onClose: () => void;
  onFollow: (correlationId: string) => void;
}) {
  return (
    <Drawer
      open={event !== null}
      onClose={onClose}
      title={event ? <EventName type={event.event_type} stream={event.stream} /> : ""}
      subtitle={event ? `${event.event_type} · ${formatDateTime(event.occurred_at)}` : undefined}
      footer={
        event?.correlation_id && (
          <div className="flex justify-end gap-2">
            {paymentIdOf(event) && (
              <Link
                to={`/payments/${paymentIdOf(event)}`}
                className="inline-flex h-9 items-center rounded-md border border-line-strong bg-raised px-3.5 text-[13px] font-medium text-ink hover:bg-hover"
              >
                Open payment
              </Link>
            )}
            <Button variant="primary" icon={Route} onClick={() => onFollow(event.correlation_id!)}>
              Follow correlation
            </Button>
          </div>
        )
      }
    >
      {event && (
        <div className="space-y-5">
          <DescriptionList
            items={[
              { label: "Stream entry", value: <span className="font-mono text-[12px]">{event.id}</span> },
              { label: "Stream", value: <StreamTag stream={event.stream} /> },
              { label: "Event ID", value: <IdChip id={event.event_id} full />, wide: true },
              { label: "Source", value: event.source },
              { label: "Occurred", value: formatTime(event.occurred_at, true) },
              { label: "Correlation ID", value: <span className="font-mono text-[12px] break-all">{event.correlation_id ?? "—"}</span>, wide: true },
            ]}
          />
          <div>
            <div className="label-caps mb-2">Payload</div>
            <pre className="overflow-x-auto rounded-lg border border-line bg-page p-3 font-mono text-[12px] leading-relaxed text-ink-2">
              {JSON.stringify(event.payload, null, 2)}
            </pre>
          </div>
        </div>
      )}
    </Drawer>
  );
}
