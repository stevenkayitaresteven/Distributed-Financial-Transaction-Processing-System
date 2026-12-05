import { ChartLine, CircleCheck, Coins, Hash, Timer } from "lucide-react";
import { useState } from "react";
import { Bar, BarChart, BarStack, CartesianGrid, Tooltip, XAxis, YAxis } from "recharts";

import {
  BarList,
  LatencyChart,
  LatencyLegend,
  StatusLegend,
  StatusVolumeChart,
  StatusVolumeTable,
  ValueChart,
} from "@/components/charts/charts";
import { ChartCard, ChartLegend, seriesTooltip } from "@/components/charts/parts";
import { axisProps, BAR_MAX, BAR_RADIUS, CHART, gridProps } from "@/components/charts/theme";
import { AccountRef } from "@/components/domain";
import { Card, PageHeader } from "@/components/ui/Card";
import { Segmented, Select } from "@/components/ui/controls";
import { DataTable } from "@/components/ui/DataTable";
import { ErrorState, LoadingBlock } from "@/components/ui/feedback";
import { StatTile } from "@/components/ui/StatTile";
import {
  CURRENCIES,
  formatBucket,
  formatDateTime,
  formatMoney,
  formatMoneyCompact,
  formatMs,
  formatNumber,
  formatPercent,
  humanize,
} from "@/lib/format";
import { useTitle, useUrlState, WINDOWS, windowOf } from "@/lib/hooks";
import type { WindowKey } from "@/lib/hooks";
import { usePaymentStats } from "@/lib/queries";
import { useSettings } from "@/lib/settings";
import { rollup } from "@/lib/stats";
import type { Currency, PaymentStats, StatsBucket } from "@/lib/types";

export function AnalyticsPage() {
  useTitle("Analytics");
  const [windowKey, setWindowKey] = useUrlState<WindowKey>("window", "7d");
  const window = windowOf(windowKey);
  const { defaultCurrency } = useSettings();
  const [currency, setCurrency] = useState<Currency>(defaultCurrency);
  const stats = usePaymentStats(window.hours, window.bucket);

  return (
    <>
      <PageHeader
        icon={<ChartLine className="size-5" />}
        title="Analytics"
        description="How much moves, how it ends, how fast it settles, and who moves it."
        actions={
          <>
            <Select aria-label="Currency" value={currency} onChange={(e) => setCurrency(e.target.value as Currency)} className="h-8 w-24 text-[13px]">
              {CURRENCIES.map((c) => (
                <option key={c}>{c}</option>
              ))}
            </Select>
            <Segmented
              label="Time window"
              value={window.value}
              onChange={setWindowKey}
              options={WINDOWS.map((w) => ({ value: w.value, label: w.label }))}
            />
          </>
        }
      />
      {stats.isPending ? (
        <LoadingBlock rows={10} />
      ) : !stats.data ? (
        <Card>
          <ErrorState error={stats.error} onRetry={() => void stats.refetch()} />
        </Card>
      ) : (
        <AnalyticsBody stats={stats.data} bucket={window.bucket} label={window.label} currency={currency} />
      )}
    </>
  );
}

function AnalyticsBody({
  stats,
  bucket,
  label,
  currency,
}: {
  stats: PaymentStats;
  bucket: StatsBucket;
  label: string;
  currency: Currency;
}) {
  const totals = rollup(stats.window_totals);
  const completedValue = totals.completedAmount[currency] ?? 0;
  const completedInCurrency = stats.window_totals
    .filter((t) => t.status === "COMPLETED" && t.currency === currency)
    .reduce((acc, t) => acc + t.payments, 0);

  return (
    <>
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4">
        <StatTile label={`Payments · ${label}`} icon={Hash} value={formatNumber(totals.payments)} context={`${formatNumber(totals.pending)} still pending`} />
        <StatTile label="Success rate" icon={CircleCheck} value={formatPercent(totals.successRate)} context={`${formatNumber(totals.completed)} completed · ${formatNumber(totals.declined)} declined`} />
        <StatTile
          label={`Average payment · ${currency}`}
          icon={Coins}
          value={completedInCurrency ? formatMoney(Math.round(completedValue / completedInCurrency), currency) : "—"}
          context={`${formatMoneyCompact(completedValue, currency)} completed in total`}
        />
        <StatTile
          label="Settlement p95"
          icon={Timer}
          value={formatMs(stats.latency.p95_ms)}
          context={`p50 ${formatMs(stats.latency.p50_ms)} · p99 ${formatMs(stats.latency.p99_ms)} · ${formatNumber(stats.latency.samples)} samples`}
        />
      </div>
      <div className="mt-4 grid grid-cols-1 gap-4 xl:grid-cols-12">
        <ChartCard
          className="xl:col-span-8"
          title="Payments by outcome"
          subtitle={`Per ${bucket}`}
          legend={<StatusLegend />}
          chart={<StatusVolumeChart series={stats.series} bucket={bucket} height={260} />}
          table={<StatusVolumeTable series={stats.series} bucket={bucket} />}
        />
        <Card className="xl:col-span-4" title="Decline reasons" subtitle={`All declines in the last ${label}`}>
          <BarList
            color={CHART.status.critical}
            items={stats.decline_reasons.map((r) => ({ key: r.reason, label: humanize(r.reason), value: r.payments }))}
            empty={<p className="py-6 text-center text-xs text-ink-3">No declines in this window.</p>}
          />
          <p className="mt-4 text-xs text-ink-3">
            Declines are decided by the ledger, the single writer of balances: it rejects a transaction rather than let a
            balance go negative.
          </p>
        </Card>
        <ChartCard
          className="xl:col-span-6"
          title={`Completed value · ${currency}`}
          subtitle={`Per ${bucket}, minor units summed exactly`}
          legend={<ChartLegend items={[{ label: `Completed value (${currency})`, color: CHART.series[0] }]} />}
          chart={<ValueChart series={stats.series} bucket={bucket} currency={currency} height={240} />}
        />
        <MixChart className="xl:col-span-6" stats={stats} bucket={bucket} />
        <ChartCard
          className="xl:col-span-6"
          title="Settlement latency"
          subtitle="From created to completed or declined"
          legend={<LatencyLegend />}
          chart={<LatencyChart series={stats.series} bucket={bucket} height={240} />}
        />
        <AmountHistogram className="xl:col-span-6" stats={stats} currency={currency} />
        <Card className="xl:col-span-12" title="Most active accounts" subtitle="Either side of a completed payment in this window" bodyClassName="p-0">
          <DataTable
            dense
            caption="Most active accounts"
            rows={stats.top_accounts}
            rowKey={(a) => `${a.account_id}-${a.currency}`}
            empty={<p className="p-5 text-xs text-ink-3">No completed payments in this window.</p>}
            columns={[
              { key: "account", header: "Account", cell: (a) => <AccountRef id={a.account_id} /> },
              { key: "payments", header: "Payments", align: "right", cell: (a) => formatNumber(a.payments) },
              { key: "amount", header: "Value", align: "right", cell: (a) => formatMoney(a.amount, a.currency) },
              {
                key: "share",
                header: "Share of payments",
                hideBelow: "md",
                cell: (a) => (
                  <div className="flex items-center gap-2">
                    <div className="h-1.5 w-32 overflow-hidden rounded-full bg-raised" aria-hidden>
                      <div className="h-full rounded-full bg-accent" style={{ width: `${(a.payments / Math.max(1, totals.completed)) * 100}%` }} />
                    </div>
                    <span className="num text-xs text-ink-3">{formatPercent(a.payments / Math.max(1, totals.completed))}</span>
                  </div>
                ),
              },
            ]}
          />
        </Card>
      </div>
    </>
  );
}

/** Transfers vs deposits per bucket: two categories, the first two series slots. */
function MixChart({ stats, bucket, className }: { stats: PaymentStats; bucket: StatsBucket; className?: string }) {
  const data = stats.series.map((p) => ({
    label: formatBucket(p.bucket_start, bucket),
    title: formatDateTime(p.bucket_start),
    transfers: p.transfers,
    deposits: p.deposits,
  }));
  return (
    <ChartCard
      className={className}
      title="Transfers and deposits"
      subtitle={`Payments per ${bucket} by type`}
      legend={
        <ChartLegend
          items={[
            { label: "Transfers", color: CHART.series[0] },
            { label: "Deposits", color: CHART.series[1] },
          ]}
        />
      }
      chart={
        <BarChart data={data} responsive style={{ width: "100%", height: 240 }} margin={{ top: 4, right: 4, bottom: 0, left: -8 }}>
          <CartesianGrid {...gridProps} />
          <XAxis {...axisProps} dataKey="label" minTickGap={28} interval="preserveStartEnd" />
          <YAxis {...axisProps} allowDecimals={false} width={44} />
          <Tooltip
            cursor={{ fill: CHART.cursor }}
            content={seriesTooltip({ title: (_, d) => String(d?.title ?? ""), format: (v) => formatNumber(v), shape: "rect" })}
          />
          <BarStack radius={BAR_RADIUS}>
            <Bar dataKey="transfers" name="Transfers" fill={CHART.series[0]} maxBarSize={BAR_MAX} isAnimationActive={false} />
            <Bar dataKey="deposits" name="Deposits" fill={CHART.series[1]} maxBarSize={BAR_MAX} isAnimationActive={false} />
          </BarStack>
        </BarChart>
      }
    />
  );
}

/** Payments per order of magnitude of the amount, in one currency. */
function AmountHistogram({ stats, currency, className }: { stats: PaymentStats; currency: Currency; className?: string }) {
  const data = stats.amount_histogram
    .filter((b) => b.currency === currency)
    .map((b) => ({
      label: formatMoneyCompact(10 ** b.magnitude, currency),
      range: `${formatMoney(10 ** b.magnitude, currency)} – ${formatMoney(10 ** (b.magnitude + 1), currency)}`,
      payments: b.payments,
    }));
  return (
    <ChartCard
      className={className}
      title={`Amount distribution · ${currency}`}
      subtitle="Payments per order of magnitude (log scale bins)"
      chart={
        !data.length ? (
          <div className="grid h-[240px] place-items-center text-xs text-ink-3">No {currency} payments in this window.</div>
        ) : (
          <BarChart data={data} responsive style={{ width: "100%", height: 240 }} margin={{ top: 4, right: 4, bottom: 0, left: -8 }}>
            <CartesianGrid {...gridProps} />
            <XAxis {...axisProps} dataKey="label" />
            <YAxis {...axisProps} allowDecimals={false} width={44} />
            <Tooltip
              cursor={{ fill: CHART.cursor }}
              content={seriesTooltip({ title: (_, d) => String(d?.range ?? ""), format: (v) => formatNumber(v), shape: "rect" })}
            />
            <Bar dataKey="payments" name="Payments" fill={CHART.series[0]} radius={BAR_RADIUS} maxBarSize={48} isAnimationActive={false} />
          </BarChart>
        )
      }
    />
  );
}

