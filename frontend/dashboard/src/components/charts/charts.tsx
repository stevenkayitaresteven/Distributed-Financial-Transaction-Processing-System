/**
 * The dashboard's recurring charts. Status colors appear only where the series
 * *is* a status (completed / pending / declined); everything else uses the
 * categorical slots in their fixed order.
 */
import { CircleCheck, CircleX, Clock } from "lucide-react";
import type { ReactNode } from "react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  BarStack,
  CartesianGrid,
  Line,
  LineChart,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { DataTable } from "@/components/ui/DataTable";
import { formatBucket, formatCompact, formatDateTime, formatMoney, formatMoneyCompact, formatMs, formatNumber } from "@/lib/format";
import type { Currency, SeriesPoint, StatsBucket } from "@/lib/types";

import { ChartLegend, seriesTooltip } from "./parts";
import { axisProps, BAR_MAX, CHART, gridProps } from "./theme";

export const STATUS_SERIES = [
  { key: "completed", label: "Completed", color: CHART.status.good, icon: CircleCheck },
  { key: "pending", label: "Pending", color: CHART.status.warn, icon: Clock },
  { key: "declined", label: "Declined", color: CHART.status.critical, icon: CircleX },
] as const;

export function StatusLegend() {
  return (
    <ChartLegend
      items={STATUS_SERIES.map((s) => ({
        label: s.label,
        color: s.color,
        icon: (
          <span className="flex items-center gap-1" aria-hidden>
            <span className="size-2.5 rounded-[2px]" style={{ background: s.color }} />
            <s.icon className="size-3.5" style={{ color: s.color }} />
          </span>
        ),
      }))}
    />
  );
}

interface BucketRow {
  label: string;
  title: string;
  point: SeriesPoint;
}

function bucketRows(series: readonly SeriesPoint[], bucket: StatsBucket): BucketRow[] {
  return series.map((point) => ({
    label: formatBucket(point.bucket_start, bucket),
    title: formatDateTime(point.bucket_start),
    point,
  }));
}

/** Ticks a little apart on long series. */
const timeAxis = { ...axisProps, dataKey: "label", minTickGap: 28, interval: "preserveStartEnd" as const };

/** Payments per bucket, stacked by outcome. */
export function StatusVolumeChart({
  series,
  bucket,
  height = 260,
}: {
  series: readonly SeriesPoint[];
  bucket: StatsBucket;
  /** Pixels, or "100%" to fill a sized parent. */
  height?: number | string;
}) {
  const data = bucketRows(series, bucket).map((row) => ({
    label: row.label,
    title: row.title,
    completed: row.point.completed,
    pending: row.point.pending,
    declined: row.point.declined,
    total: row.point.payments,
  }));
  return (
    <BarChart data={data} responsive style={{ width: "100%", height }} margin={{ top: 4, right: 4, bottom: 0, left: -8 }}>
      <CartesianGrid {...gridProps} />
      <XAxis {...timeAxis} />
      <YAxis {...axisProps} allowDecimals={false} tickFormatter={(v: number) => formatCompact(v)} width={44} />
      <Tooltip
        cursor={{ fill: CHART.cursor }}
        content={seriesTooltip({
          title: (_, d) => String(d?.title ?? ""),
          format: (v) => formatNumber(v),
          shape: "rect",
          footer: (d) => `${formatNumber(Number(d?.total ?? 0))} payments`,
        })}
      />
      <BarStack radius={[4, 4, 0, 0]}>
        {STATUS_SERIES.map((s) => (
          <Bar key={s.key} dataKey={s.key} name={s.label} fill={s.color} maxBarSize={BAR_MAX} isAnimationActive={false} />
        ))}
      </BarStack>
    </BarChart>
  );
}

export function StatusVolumeTable({ series, bucket }: { series: readonly SeriesPoint[]; bucket: StatsBucket }) {
  const rows = bucketRows(series, bucket)
    .filter((row) => row.point.payments > 0)
    .reverse();
  return (
    <DataTable
      dense
      caption="Payments per period by outcome"
      rows={rows}
      rowKey={(row) => row.point.bucket_start}
      empty={<p className="p-6 text-center text-xs text-ink-3">No payments in this window.</p>}
      columns={[
        { key: "t", header: "Period starting", cell: (row) => row.title },
        { key: "c", header: "Completed", align: "right", cell: (row) => formatNumber(row.point.completed) },
        { key: "p", header: "Pending", align: "right", cell: (row) => formatNumber(row.point.pending) },
        { key: "d", header: "Declined", align: "right", cell: (row) => formatNumber(row.point.declined) },
        { key: "n", header: "Total", align: "right", cell: (row) => formatNumber(row.point.payments) },
      ]}
    />
  );
}

/** Completed value per bucket in one currency: a single series, the accent wash. */
export function ValueChart({
  series,
  bucket,
  currency,
  height = 260,
}: {
  series: readonly SeriesPoint[];
  bucket: StatsBucket;
  currency: Currency;
  height?: number | string;
}) {
  const data = bucketRows(series, bucket).map((row) => ({
    label: row.label,
    title: row.title,
    value: row.point.completed_amount[currency] ?? 0,
  }));
  const id = `value-${currency}`;
  return (
    <AreaChart data={data} responsive style={{ width: "100%", height }} margin={{ top: 4, right: 4, bottom: 0, left: 0 }}>
      <defs>
        <linearGradient id={id} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={CHART.series[0]} stopOpacity={0.18} />
          <stop offset="100%" stopColor={CHART.series[0]} stopOpacity={0.02} />
        </linearGradient>
      </defs>
      <CartesianGrid {...gridProps} />
      <XAxis {...timeAxis} />
      <YAxis {...axisProps} width={56} tickFormatter={(v: number) => formatMoneyCompact(v, currency)} />
      <Tooltip
        cursor={{ stroke: CHART.axis }}
        content={seriesTooltip({
          title: (_, d) => String(d?.title ?? ""),
          format: (v) => formatMoney(v, currency),
        })}
      />
      <Area
        type="monotone"
        dataKey="value"
        name={`Completed value (${currency})`}
        stroke={CHART.series[0]}
        strokeWidth={2}
        fill={`url(#${id})`}
        isAnimationActive={false}
        activeDot={{ r: 3.5, strokeWidth: 2, stroke: CHART.surface }}
      />
    </AreaChart>
  );
}

/** Settlement latency percentiles (created -> completed/declined). */
export function LatencyChart({
  series,
  bucket,
  height = 220,
}: {
  series: readonly SeriesPoint[];
  bucket: StatsBucket;
  height?: number;
}) {
  const data = bucketRows(series, bucket).map((row) => ({
    label: row.label,
    title: row.title,
    p50: row.point.latency_p50_ms,
    p95: row.point.latency_p95_ms,
  }));
  return (
    <LineChart data={data} responsive style={{ width: "100%", height }} margin={{ top: 4, right: 4, bottom: 0, left: -4 }}>
      <CartesianGrid {...gridProps} />
      <XAxis {...timeAxis} />
      <YAxis {...axisProps} width={52} tickFormatter={(v: number) => formatMs(v)} />
      <Tooltip
        cursor={{ stroke: CHART.axis }}
        content={seriesTooltip({ title: (_, d) => String(d?.title ?? ""), format: (v) => formatMs(v) })}
      />
      {(
        [
          ["p50", "p50", CHART.series[0]],
          ["p95", "p95", CHART.series[1]],
        ] as const
      ).map(([key, name, color]) => (
        <Line
          key={key}
          type="monotone"
          dataKey={key}
          name={name}
          stroke={color}
          strokeWidth={2}
          dot={false}
          connectNulls
          isAnimationActive={false}
          activeDot={{ r: 3.5, strokeWidth: 2, stroke: CHART.surface }}
        />
      ))}
    </LineChart>
  );
}

export function LatencyLegend() {
  return (
    <ChartLegend
      items={[
        { label: "p50", color: CHART.series[0], shape: "line" },
        { label: "p95", color: CHART.series[1], shape: "line" },
      ]}
    />
  );
}

/**
 * Ranked horizontal bars in plain HTML: label, value, a bar in one color. Used
 * for rule hits, decline reasons and top accounts, where the label is the point.
 */
export function BarList({
  items,
  format = (v) => formatNumber(v),
  color = CHART.series[0],
  empty,
}: {
  items: { key: string; label: ReactNode; value: number; detail?: ReactNode; color?: string }[];
  format?: (value: number) => string;
  color?: string;
  empty?: ReactNode;
}) {
  if (!items.length) return <>{empty ?? <p className="py-6 text-center text-xs text-ink-3">Nothing yet.</p>}</>;
  const max = Math.max(...items.map((item) => item.value), 1);
  return (
    <ul className="space-y-2.5">
      {items.map((item) => (
        <li key={item.key} className="min-w-0">
          <div className="mb-1 flex items-baseline justify-between gap-3 text-[13px]">
            <span className="min-w-0 truncate text-ink">{item.label}</span>
            <span className="num shrink-0 font-medium text-ink">
              {format(item.value)}
              {item.detail && <span className="ml-1.5 font-normal text-ink-3">{item.detail}</span>}
            </span>
          </div>
          <div className="h-1.5 overflow-hidden rounded-full bg-raised" aria-hidden>
            <div
              className="h-full rounded-full"
              style={{ width: `${Math.max(1.5, (item.value / max) * 100)}%`, background: item.color ?? color }}
            />
          </div>
        </li>
      ))}
    </ul>
  );
}

/** A proportion bar split into labelled parts (e.g. LOW/MEDIUM/HIGH), with a legend. */
export function SplitBar({
  parts,
  format = (v) => formatNumber(v),
}: {
  parts: { key: string; label: string; value: number; color: string; icon?: ReactNode }[];
  format?: (value: number) => string;
}) {
  const total = parts.reduce((acc, part) => acc + part.value, 0);
  return (
    <div>
      <div className="flex h-2.5 gap-0.5 overflow-hidden rounded-full bg-raised">
        {total > 0 &&
          parts
            .filter((part) => part.value > 0)
            .map((part) => (
              <div
                key={part.key}
                className="h-full first:rounded-l-full last:rounded-r-full"
                style={{ width: `${(part.value / total) * 100}%`, background: part.color }}
                title={`${part.label}: ${format(part.value)}`}
              />
            ))}
      </div>
      <ul className="mt-2.5 flex flex-wrap gap-x-4 gap-y-1 text-xs">
        {parts.map((part) => (
          <li key={part.key} className="flex items-center gap-1.5 text-ink-2">
            {part.icon ?? <span className="size-2.5 rounded-[2px]" style={{ background: part.color }} aria-hidden />}
            {part.label}
            <span className="num font-medium text-ink">{format(part.value)}</span>
            {total > 0 && <span className="num text-ink-3">{((part.value / total) * 100).toFixed(0)}%</span>}
          </li>
        ))}
      </ul>
    </div>
  );
}
