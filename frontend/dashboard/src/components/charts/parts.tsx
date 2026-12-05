import { useState } from "react";
import type { ReactNode } from "react";
import { Area, AreaChart, YAxis } from "recharts";

import { Card } from "@/components/ui/Card";
import { Segmented } from "@/components/ui/controls";

import { CHART } from "./theme";

export interface TooltipRow {
  name: string;
  value: string;
  color: string;
  shape?: "line" | "rect";
}

/**
 * The hover readout: values lead, labels follow, every series at that X, keyed
 * with a short line of the series color. Text stays in text inks.
 */
export function TooltipCard({ title, rows, footer }: { title: ReactNode; rows: TooltipRow[]; footer?: ReactNode }) {
  return (
    <div className="min-w-44 rounded-lg border border-line-strong bg-[#0d1628]/95 px-3 py-2.5 shadow-xl shadow-black/40 backdrop-blur">
      <div className="mb-1.5 text-[11px] font-medium text-ink-3">{title}</div>
      <div className="space-y-1">
        {rows.map((row) => (
          <div key={row.name} className="flex items-center gap-2 text-xs">
            <span
              aria-hidden
              className={row.shape === "rect" ? "size-2.5 shrink-0 rounded-[2px]" : "h-0.5 w-3 shrink-0 rounded-full"}
              style={{ background: row.color }}
            />
            <span className="num font-semibold text-ink">{row.value}</span>
            <span className="truncate text-ink-2">{row.name}</span>
          </div>
        ))}
      </div>
      {footer && <div className="mt-1.5 border-t border-line pt-1.5 text-[11px] text-ink-3">{footer}</div>}
    </div>
  );
}

/** Recharts passes `{active, payload, label}` to custom tooltip content. */
export interface RechartsTooltipProps {
  active?: boolean;
  label?: string | number;
  payload?: readonly {
    name?: unknown;
    value?: unknown;
    color?: string;
    fill?: string;
    stroke?: string;
    dataKey?: unknown;
    payload?: Record<string, unknown>;
  }[];
}

export function seriesTooltip({
  title,
  format,
  shape = "line",
  footer,
}: {
  title: (label: string | number | undefined, datum: Record<string, unknown> | undefined) => ReactNode;
  format: (value: number, name: string) => string;
  shape?: "line" | "rect";
  footer?: (datum: Record<string, unknown> | undefined) => ReactNode;
}) {
  return function SeriesTooltip({ active, payload, label }: RechartsTooltipProps) {
    if (!active || !payload?.length) return null;
    const datum = payload[0]?.payload;
    return (
      <TooltipCard
        title={title(label, datum)}
        footer={footer?.(datum)}
        rows={payload.map((entry) => ({
          name: String(entry.name ?? entry.dataKey ?? ""),
          value: format(Number(entry.value ?? 0), String(entry.name ?? "")),
          color: entry.color ?? entry.stroke ?? entry.fill ?? CHART.ink3,
          shape,
        }))}
      />
    );
  };
}

export interface LegendItem {
  label: string;
  color: string;
  shape?: "line" | "rect";
  icon?: ReactNode;
}

/** Legend mirrors the mark: rect for bars and areas, line for lines. */
export function ChartLegend({ items }: { items: LegendItem[] }) {
  return (
    <ul className="flex flex-wrap items-center gap-x-4 gap-y-1.5 text-xs text-ink-2">
      {items.map((item) => (
        <li key={item.label} className="flex items-center gap-1.5">
          {item.icon ?? (
            <span
              aria-hidden
              className={item.shape === "line" ? "h-0.5 w-3.5 rounded-full" : "size-2.5 rounded-[2px]"}
              style={{ background: item.color }}
            />
          )}
          {item.label}
        </li>
      ))}
    </ul>
  );
}

/**
 * A chart in a card, with its table-view twin one click away: the table is the
 * accessible equivalent, and the place to read exact values.
 */
export function ChartCard({
  title,
  subtitle,
  actions,
  legend,
  chart,
  table,
  className,
  footer,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  legend?: ReactNode;
  chart: ReactNode;
  table?: ReactNode;
  className?: string;
  footer?: ReactNode;
}) {
  const [view, setView] = useState<"chart" | "table">("chart");
  return (
    <Card
      title={title}
      subtitle={subtitle}
      className={className}
      actions={
        <>
          {actions}
          {table && (
            <Segmented
              size="sm"
              label="View"
              value={view}
              onChange={setView}
              options={[
                { value: "chart", label: "Chart" },
                { value: "table", label: "Table" },
              ]}
            />
          )}
        </>
      }
    >
      {view === "chart" || !table ? (
        <div className="flex h-full flex-col gap-3">
          {legend}
          <div className="min-h-0 flex-1">{chart}</div>
          {footer}
        </div>
      ) : (
        <div className="-m-4 max-h-80 overflow-auto">{table}</div>
      )}
    </Card>
  );
}

/** A 12-ish point trend for stat tiles: de-emphasis wash, accent line. */
export function Sparkline({ values, color = CHART.series[0] }: { values: number[]; color?: string }) {
  if (values.length < 2) return null;
  const data = values.map((value, index) => ({ index, value }));
  const id = `spark-${color.slice(1)}`;
  return (
    <AreaChart data={data} responsive style={{ width: "100%", height: "100%" }} margin={{ top: 2, right: 2, bottom: 2, left: 2 }}>
      <defs>
        <linearGradient id={id} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={color} stopOpacity={0.22} />
          <stop offset="100%" stopColor={color} stopOpacity={0} />
        </linearGradient>
      </defs>
      <YAxis hide domain={[0, "dataMax"]} />
      <Area
        type="monotone"
        dataKey="value"
        stroke={color}
        strokeWidth={1.75}
        fill={`url(#${id})`}
        isAnimationActive={false}
        dot={false}
        activeDot={false}
      />
    </AreaChart>
  );
}
