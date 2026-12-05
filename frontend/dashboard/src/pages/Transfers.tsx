import { clsx } from "clsx";
import { ArrowLeftRight, ArrowRight, ChevronRight, Radio } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router";

import { AccountRef, Money } from "@/components/domain";
import { PaymentForm } from "@/components/PaymentForm";
import { StatusBadge } from "@/components/ui/Badge";
import { Card, PageHeader } from "@/components/ui/Card";
import { IdChip, Segmented } from "@/components/ui/controls";
import { EmptyState, LoadingBlock } from "@/components/ui/feedback";
import { PAYMENT_STAGES } from "@/lib/events";
import { formatMs, formatNumber, formatRelative, humanize } from "@/lib/format";
import { useNow, useTitle } from "@/lib/hooks";
import { useLive, useLiveEvent } from "@/lib/live";
import { applyEvents, elapsed, stageLatencies, startedAt } from "@/lib/pipeline";
import type { Track, Tracks } from "@/lib/pipeline";
import { useEvents } from "@/lib/queries";

const SHOWN = 25;
const STATS_SAMPLE = 50; // the pipeline as it runs now, not as it ran last week
const RECENT_MS = 60 * 60_000;
const MIN_RECENT = 3;

export function TransfersPage() {
  useTitle("Transfers");
  const live = useLive();
  const now = useNow(15_000);
  const [scope, setScope] = useState<"TRANSFER" | "ALL">("TRANSFER");
  const [tracks, setTracks] = useState<Tracks>(() => new Map());

  // History first (the last few hundred pipeline events), then everything live.
  const history = useEvents({ stream: ["payments", "risk", "ledger", "notifications"], limit: 400 });
  useEffect(() => {
    if (history.data) setTracks((current) => applyEvents(current, history.data.items));
  }, [history.data]);
  useLiveEvent((event) => setTracks((current) => applyEvents(current, [event])));

  const all = useMemo(() => [...tracks.values()].filter((t) => t.stages.created), [tracks]);
  const scoped = scope === "ALL" ? all : all.filter((t) => t.kind === "TRANSFER");
  const newest = [...scoped].sort((a, b) => startedAt(b) - startedAt(a));
  const shown = newest.slice(0, SHOWN);
  // Prefer the last hour: older payments can carry stages that were backfilled
  // long after the fact (e.g. risk scores from before the risk service ran).
  const recent = newest.filter((t) => now - startedAt(t) < RECENT_MS).slice(0, STATS_SAMPLE);
  const sampleIsRecent = recent.length >= MIN_RECENT;
  const sample = sampleIsRecent ? recent : newest.slice(0, STATS_SAMPLE);
  const latencies = stageLatencies(sample);
  const noun = scope === "ALL" ? "payments" : "transfers";

  return (
    <>
      <PageHeader
        icon={<ArrowLeftRight className="size-5" />}
        title="Transfers"
        description="Send a transfer and watch it cross the services: payment, risk, ledger and notification, one event at a time."
        actions={
          <span className="inline-flex items-center gap-2 text-xs text-ink-2">
            <Radio className={clsx("size-4", live.status === "open" ? "text-good-ink" : "text-ink-3")} aria-hidden />
            {live.status === "open" ? "Following the live event feed" : `Live feed ${live.status}`}
          </span>
        }
      />
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <Card className="self-start xl:col-span-5" title="Quick transfer" subtitle="Between two customer accounts in the same currency">
          <PaymentForm allowKinds={["TRANSFER"]} compact />
        </Card>
        <Card
          className="xl:col-span-7"
          title="Pipeline"
          subtitle={
            sampleIsRecent
              ? `Median time from creation to each stage, over ${formatNumber(sample.length)} ${noun} in the last hour`
              : `Median time from creation to each stage, over the latest ${formatNumber(sample.length)} ${noun}`
          }
        >
          <ol className="grid grid-cols-1 gap-2 sm:grid-cols-5">
            {PAYMENT_STAGES.map((stage, index) => (
              <li key={stage.key} className="relative">
                <div className="h-full rounded-lg border border-line bg-page/60 p-3">
                  <div className="label-caps">Step {index + 1}</div>
                  <div className="mt-1 text-[13px] font-semibold text-ink">{stage.label}</div>
                  <div className="mt-0.5 truncate text-[11px] text-ink-3">{stage.service}</div>
                  <div className="num mt-3 text-lg font-semibold text-ink">
                    {index === 0 ? "0 ms" : latencies[stage.key] === null ? "—" : `+${formatMs(latencies[stage.key])}`}
                  </div>
                  <div className="truncate font-mono text-[10px] text-ink-3">{stage.types.join(" / ")}</div>
                </div>
                {index < PAYMENT_STAGES.length - 1 && (
                  <ChevronRight
                    className="absolute top-1/2 -right-2.5 z-10 hidden size-4 -translate-y-1/2 text-ink-3 sm:block"
                    aria-hidden
                  />
                )}
              </li>
            ))}
          </ol>
          <p className="mt-3 text-xs text-ink-3">
            Each service consumes the previous event from Redis Streams and publishes its own through a transactional
            outbox, so a stage is never skipped, only delayed.
          </p>
        </Card>
        <Card
          className="xl:col-span-12"
          title="Live tracker"
          subtitle="Newest first. Stages light up as their events arrive."
          bodyClassName="p-0"
          actions={
            <Segmented
              size="sm"
              label="Payments shown"
              value={scope}
              onChange={setScope}
              options={[
                { value: "TRANSFER", label: "Transfers" },
                { value: "ALL", label: "All payments" },
              ]}
            />
          }
        >
          {history.isPending && !shown.length ? (
            <LoadingBlock rows={6} />
          ) : !shown.length ? (
            <EmptyState icon={ArrowLeftRight} title="Nothing to follow yet">
              Send a transfer: it appears here within milliseconds.
            </EmptyState>
          ) : (
            <TrackerTable tracks={shown} />
          )}
        </Card>
      </div>
    </>
  );
}

function TrackerTable({ tracks }: { tracks: Track[] }) {
  const navigate = useNavigate();
  const now = useNow(2_000);
  return (
    <div className="relative overflow-x-auto">
      <table className="w-full text-[13px]">
        <caption className="sr-only">Payments in the pipeline</caption>
        <thead>
          <tr className="border-b border-line text-[11px] font-semibold tracking-wide whitespace-nowrap text-ink-3 uppercase">
            <th scope="col" className="px-4 py-2.5 text-left">Payment</th>
            <th scope="col" className="px-4 py-2.5 text-left">From → To</th>
            <th scope="col" className="px-4 py-2.5 text-right">Amount</th>
            <th scope="col" className="px-4 py-2.5 text-left">Stages</th>
            <th scope="col" className="px-4 py-2.5 text-left">Outcome</th>
            <th scope="col" className="px-4 py-2.5 text-right">Total</th>
          </tr>
        </thead>
        <tbody>
          {tracks.map((track) => {
            const fresh = now - startedAt(track) < 6_000;
            return (
              <tr
                key={track.paymentId}
                tabIndex={0}
                onClick={() => navigate(`/payments/${track.paymentId}`)}
                onKeyDown={(e) => e.key === "Enter" && navigate(`/payments/${track.paymentId}`)}
                className={clsx(
                  "cursor-pointer border-b border-line/70 last:border-0 hover:bg-raised/70",
                  fresh && "animate-[flash_2s_ease-out]",
                )}
              >
                <td className="px-4 py-2.5">
                  <IdChip id={track.paymentId} to={`/payments/${track.paymentId}`} />
                  <div className="text-[11px] text-ink-3">{formatRelative(new Date(startedAt(track)).toISOString(), now)}</div>
                </td>
                <td className="px-4 py-2.5">
                  <span className="flex items-center gap-1.5">
                    <AccountRef id={track.from} />
                    <ArrowRight className="size-3 shrink-0 text-ink-3" aria-hidden />
                    <AccountRef id={track.to} />
                  </span>
                </td>
                <td className="num px-4 py-2.5 text-right">
                  {track.amount !== null && track.currency ? <Money amount={track.amount} currency={track.currency} /> : "—"}
                </td>
                <td className="px-4 py-2.5">
                  <StageBar track={track} />
                </td>
                <td className="px-4 py-2.5">
                  {track.outcome ? (
                    <span className="flex flex-col items-start gap-0.5">
                      <StatusBadge status={track.outcome} />
                      {track.reason && <span className="text-[11px] text-ink-3">{humanize(track.reason)}</span>}
                    </span>
                  ) : (
                    <StatusBadge status="PENDING" label="In flight" />
                  )}
                </td>
                <td className="num px-4 py-2.5 text-right text-ink-2">{formatMs(elapsed(track))}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

/** Five segments, one per stage: filled when reached, red when it failed, with the time in the title. */
function StageBar({ track }: { track: Track }) {
  const created = track.stages.created?.at ?? 0;
  return (
    <ol className="flex items-center gap-1" aria-label="Pipeline stages">
      {PAYMENT_STAGES.map((stage) => {
        const mark = track.stages[stage.key];
        const label = mark
          ? `${stage.label}: ${mark.failed ? "failed" : "done"} at +${formatMs(mark.at - created)}`
          : `${stage.label}: waiting`;
        return (
          <li key={stage.key} title={label} className="flex flex-col items-center gap-1">
            <span
              className={clsx(
                "h-1.5 w-9 rounded-full transition-colors",
                !mark ? "bg-raised" : mark.failed ? "bg-critical" : "bg-accent",
              )}
            />
            <span className={clsx("text-[10px] leading-none", mark ? "text-ink-2" : "text-ink-3")}>{stage.label.split(" ")[0]}</span>
            <span className="sr-only">{label}</span>
          </li>
        );
      })}
    </ol>
  );
}
