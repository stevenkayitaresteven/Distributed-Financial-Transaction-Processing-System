import { clsx } from "clsx";
import {
  ArrowRight,
  CircleCheck,
  CircleX,
  Clock,
  Landmark,
  LayoutDashboard,
  Scale,
  ShieldCheck,
  ShieldExclamationPoint,
  TrendingUp,
  TriangleExclamationPoint,
} from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router";

import {
  SplitBar,
  StatusLegend,
  StatusVolumeChart,
  StatusVolumeTable,
  ValueChart,
} from "@/components/charts/charts";
import { ChartCard, ChartLegend, Sparkline } from "@/components/charts/parts";
import { CHART } from "@/components/charts/theme";
import { AccountRef, Money, RiskScore } from "@/components/domain";
import { StatusBadge, StatusDot, statusSpec, TONE_DOT } from "@/components/ui/Badge";
import { Card, PageHeader } from "@/components/ui/Card";
import { IdChip, Segmented } from "@/components/ui/controls";
import { DataTable } from "@/components/ui/DataTable";
import { EmptyState, ErrorState, LoadingBlock, Skeleton } from "@/components/ui/feedback";
import { Delta, StatTile } from "@/components/ui/StatTile";
import { formatMoney, formatMoneyCompact, formatMs, formatNumber, formatPercent, formatRelative } from "@/lib/format";
import { useNow, useTitle, useUrlState, WINDOWS, windowOf } from "@/lib/hooks";
import type { WindowKey } from "@/lib/hooks";
import {
  useAvailability,
  useBalances,
  usePayments,
  usePaymentStats,
  useRiskAssessments,
  useRiskSummary,
  useStreams,
  useTrialBalance,
} from "@/lib/queries";
import { useSettings } from "@/lib/settings";
import { currenciesIn, halfOverHalf, rollup } from "@/lib/stats";
import type { Currency } from "@/lib/types";

export function OverviewPage() {
  useTitle("Overview");
  const [windowKey, setWindowKey] = useUrlState<WindowKey>("window", "24h");
  const window = windowOf(windowKey);
  const { defaultCurrency } = useSettings();

  return (
    <>
      <PageHeader
        icon={<LayoutDashboard className="size-5" />}
        title="Overview"
        description="Money held, money moving, and whether the platform behind it is healthy."
        actions={
          <Segmented
            label="Time window"
            value={window.value}
            onChange={setWindowKey}
            options={WINDOWS.map((w) => ({ value: w.value, label: w.label }))}
          />
        }
      />
      <KpiRow hours={window.hours} bucket={window.bucket} label={window.label} currency={defaultCurrency} />
      <div className="mt-4 grid grid-cols-1 gap-4 xl:grid-cols-12">
        <VolumeCard className="xl:col-span-8" hours={window.hours} bucket={window.bucket} label={window.label} currency={defaultCurrency} />
        <div className="flex flex-col gap-4 xl:col-span-4">
          <LedgerIntegrityCard currency={defaultCurrency} />
          <RiskAlertsCard />
        </div>
        <RecentActivityCard className="xl:col-span-8" />
        <InfrastructurePanel className="xl:col-span-4" />
      </div>
    </>
  );
}

// ---------------------------------------------------------------- KPIs
function KpiRow({
  hours,
  bucket,
  label,
  currency,
}: {
  hours: number;
  bucket: "minute" | "hour" | "day" | "month";
  label: string;
  currency: Currency;
}) {
  const stats = usePaymentStats(hours, bucket);
  const balances = useBalances({ kind: "CUSTOMER", limit: 1 });
  const window = stats.data ? rollup(stats.data.window_totals) : null;
  const allTime = stats.data ? rollup(stats.data.totals) : null;
  const series = stats.data?.series ?? [];

  const holdings = balances.data?.totals ?? [];
  const primary = holdings.find((h) => h.currency === currency);
  const others = holdings.filter((h) => h.currency !== currency && h.customer_balance !== 0);

  if (stats.isError && !stats.data) {
    return (
      <Card>
        <ErrorState error={stats.error} onRetry={() => void stats.refetch()} />
      </Card>
    );
  }

  const volume = window?.completedAmount[currency] ?? 0;
  const otherVolumes = window ? currenciesIn(window.completedAmount, currency).filter((c) => c !== currency) : [];

  return (
    <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-12">
      <StatTile
        hero
        className="sm:col-span-2 xl:col-span-4"
        label="Total customer balance"
        icon={Landmark}
        loading={balances.isPending}
        value={formatMoney(primary?.customer_balance ?? 0, currency)}
        context={
          <>
            {formatNumber(primary?.customer_accounts ?? 0)} {currency} accounts
            {others.map((h) => (
              <span key={h.currency}> · {formatMoneyCompact(h.customer_balance, h.currency)}</span>
            ))}
            {" · ledger balances, live"}
          </>
        }
      />
      <StatTile
        className="xl:col-span-2"
        label={`Volume · ${label}`}
        icon={TrendingUp}
        loading={stats.isPending}
        value={formatMoneyCompact(volume, currency)}
        context={
          <>
            <TrendNote value={halfOverHalf(series, (p) => p.completed_amount[currency] ?? 0)} />
            {otherVolumes.length > 0
              ? otherVolumes.map((c) => formatMoneyCompact(window!.completedAmount[c] ?? 0, c)).join(" · ")
              : "completed value"}
          </>
        }
        trend={<Sparkline values={series.map((p) => p.completed_amount[currency] ?? 0)} />}
      />
      <StatTile
        className="xl:col-span-2"
        label={`Successful · ${label}`}
        icon={CircleCheck}
        loading={stats.isPending}
        value={formatNumber(window?.completed ?? 0)}
        context={`${formatPercent(window?.successRate ?? null)} success rate`}
        trend={<Sparkline values={series.map((p) => p.completed)} color={CHART.status.good} />}
      />
      <StatTile
        className="xl:col-span-2"
        label={`Failed · ${label}`}
        icon={CircleX}
        loading={stats.isPending}
        value={formatNumber(window?.declined ?? 0)}
        context={
          window && window.declined > 0 ? (
            <>
              {formatPercent(window.successRate === null ? null : 1 - window.successRate)} declined
            </>
          ) : (
            "no declines"
          )
        }
        trend={<Sparkline values={series.map((p) => p.declined)} color={CHART.status.critical} />}
      />
      <StatTile
        className="xl:col-span-2"
        label="Pending now"
        icon={Clock}
        loading={stats.isPending}
        value={formatNumber(allTime?.pending ?? 0)}
        context={
          stats.data?.latency.p95_ms != null
            ? `settles p50 ${formatMs(stats.data.latency.p50_ms)} · p95 ${formatMs(stats.data.latency.p95_ms)}`
            : "in flight"
        }
        trend={<Sparkline values={series.map((p) => p.pending)} color={CHART.status.warn} />}
      />
    </div>
  );
}

/** Second half of the window vs the first, only when there is something to compare. */
function TrendNote({ value }: { value: number | null }) {
  if (value === null) return null;
  return (
    <span title="Second half of the window compared with the first">
      <Delta value={value} suffix="%" />{" "}
    </span>
  );
}

// ---------------------------------------------------------------- volume
function VolumeCard({
  hours,
  bucket,
  label,
  currency,
  className,
}: {
  hours: number;
  bucket: "minute" | "hour" | "day" | "month";
  label: string;
  currency: Currency;
  className?: string;
}) {
  const stats = usePaymentStats(hours, bucket);
  const [measure, setMeasure] = useState<"count" | "value">("count");
  const series = stats.data?.series ?? [];
  const totals = stats.data ? rollup(stats.data.window_totals) : null;

  return (
    <ChartCard
      className={className}
      title="Volume over time"
      subtitle={
        measure === "count"
          ? `Payments per ${bucket} by outcome, last ${label}`
          : `Completed value in ${currency} per ${bucket}, last ${label}`
      }
      actions={
        <Segmented
          size="sm"
          label="Measure"
          value={measure}
          onChange={setMeasure}
          options={[
            { value: "count", label: "Count" },
            { value: "value", label: "Value" },
          ]}
        />
      }
      legend={
        measure === "count" ? (
          <div className="flex flex-wrap items-center justify-between gap-2">
            <StatusLegend />
            {totals && (
              <span className="text-xs text-ink-3">
                <span className="font-medium text-ink">{formatNumber(totals.payments)}</span> payments
              </span>
            )}
          </div>
        ) : (
          <ChartLegend items={[{ label: `Completed value (${currency})`, color: CHART.series[0], shape: "rect" }]} />
        )
      }
      chart={
        stats.isPending ? (
          <Skeleton className="h-[260px]" />
        ) : stats.isError && !stats.data ? (
          <ErrorState error={stats.error} onRetry={() => void stats.refetch()} />
        ) : (
          // Fill the card: the column beside it sets the row's height.
          <div className="h-full min-h-[260px]">
            {measure === "count" ? (
              <StatusVolumeChart series={series} bucket={bucket} height="100%" />
            ) : (
              <ValueChart series={series} bucket={bucket} currency={currency} height="100%" />
            )}
          </div>
        )
      }
      table={<StatusVolumeTable series={series} bucket={bucket} />}
    />
  );
}

// ---------------------------------------------------------------- ledger
function LedgerIntegrityCard({ currency }: { currency: Currency }) {
  const trial = useTrialBalance();
  const data = trial.data;
  const rows = data?.currencies ?? [];
  const shown = rows.find((r) => r.currency === currency) ?? rows[0];

  return (
    <Card
      title="Ledger integrity"
      subtitle="Double entry: every debit has an equal credit"
      actions={
        <Link to="/ledger" className="text-xs text-link hover:underline">
          Ledger
        </Link>
      }
    >
      {trial.isPending ? (
        <LoadingBlock rows={3} className="p-0" />
      ) : !data ? (
        <ErrorState error={trial.error} onRetry={() => void trial.refetch()} />
      ) : (
        <div>
          <div className="flex items-center gap-3">
            <div
              className={clsx(
                "grid size-10 shrink-0 place-items-center rounded-lg border",
                data.balanced ? "border-good/30 bg-good/10 text-good-ink" : "border-critical/35 bg-critical/12 text-critical-ink",
              )}
            >
              <Scale className="size-5" aria-hidden />
            </div>
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <span className="text-[15px] font-semibold text-ink">Σ Debit {data.balanced ? "=" : "≠"} Σ Credit</span>
                <StatusBadge status={data.balanced ? "ok" : "fail"} label={data.balanced ? "Balanced" : "Out of balance"} />
              </div>
              <p className="mt-0.5 text-xs text-ink-3">
                {formatNumber(data.accounts_checked)} accounts re-summed from postings ·{" "}
                {data.mismatches.length ? `${data.mismatches.length} mismatched` : "0 mismatches"}
              </p>
            </div>
          </div>
          {shown && (
            <dl className="mt-4 grid grid-cols-2 gap-3 rounded-lg border border-line bg-page/60 p-3">
              <div>
                <dt className="text-xs text-ink-3">Σ Debit · {shown.currency}</dt>
                <dd className="num mt-0.5 text-[13px] font-medium text-ink">{formatMoney(shown.total_debits, shown.currency)}</dd>
              </div>
              <div>
                <dt className="text-xs text-ink-3">Σ Credit · {shown.currency}</dt>
                <dd className="num mt-0.5 text-[13px] font-medium text-ink">{formatMoney(shown.total_credits, shown.currency)}</dd>
              </div>
            </dl>
          )}
          {rows.length > 1 && (
            <p className="mt-2 text-xs text-ink-3">
              {rows.filter((r) => r.balanced).length} of {rows.length} currencies balanced
            </p>
          )}
        </div>
      )}
    </Card>
  );
}

// ---------------------------------------------------------------- risk
function RiskAlertsCard() {
  const summary = useRiskSummary(24);
  const alerts = useRiskAssessments({ min_score: 0.4, limit: 4 });
  const navigate = useNavigate();
  const levels = summary.data?.by_level ?? {};

  return (
    <Card
      title="Risk alerts · 24h"
      subtitle={summary.data ? `${summary.data.model.version}, shadow mode: flags only, never blocks` : "Rules engine"}
      actions={
        <Link to="/risk" className="text-xs text-link hover:underline">
          Risk Engine
        </Link>
      }
      bodyClassName="p-0"
    >
      <div className="border-b border-line p-4">
        {summary.isPending ? (
          <Skeleton className="h-8" />
        ) : (
          <SplitBar
            parts={[
              { key: "LOW", label: "Low", value: levels.LOW ?? 0, color: CHART.status.good, icon: <ShieldCheck className="size-3.5 text-good-ink" aria-hidden /> },
              { key: "MEDIUM", label: "Medium", value: levels.MEDIUM ?? 0, color: CHART.status.warn, icon: <TriangleExclamationPoint className="size-3.5 text-warn" aria-hidden /> },
              { key: "HIGH", label: "High", value: levels.HIGH ?? 0, color: CHART.status.critical, icon: <ShieldExclamationPoint className="size-3.5 text-critical-ink" aria-hidden /> },
            ]}
          />
        )}
      </div>
      {alerts.isPending ? (
        <LoadingBlock rows={3} />
      ) : !alerts.data?.items.length ? (
        <EmptyState icon={ShieldCheck} title="No flagged payments" className="py-6">
          Nothing scored medium or high yet.
        </EmptyState>
      ) : (
        <ul>
          {alerts.data.items.map((a) => (
            <li key={a.payment_id}>
              <button
                type="button"
                onClick={() => navigate(`/payments/${a.payment_id}`)}
                className="flex w-full items-center gap-3 border-b border-line/70 px-4 py-2.5 text-left last:border-0 hover:bg-raised/70"
              >
                <StatusDot status={a.level} />
                <span className="min-w-0 flex-1 truncate text-xs text-ink-2">
                  {a.rules.map((r) => r.code).join(", ") || "no rule hit"}
                </span>
                <RiskScore score={a.score} level={a.level} />
              </button>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

// ---------------------------------------------------------------- activity
function RecentActivityCard({ className }: { className?: string }) {
  const payments = usePayments({ limit: 10 });
  const navigate = useNavigate();
  const now = useNow(5_000);

  return (
    <Card
      className={className}
      title="Recent activity"
      subtitle="Newest payments; updates as events arrive"
      actions={
        <Link to="/payments" className="inline-flex items-center gap-1 text-xs text-link hover:underline">
          All payments <ArrowRight className="size-3" />
        </Link>
      }
      bodyClassName="p-0"
    >
      {payments.isPending ? (
        <LoadingBlock rows={6} />
      ) : !payments.data ? (
        <ErrorState error={payments.error} onRetry={() => void payments.refetch()} />
      ) : (
        <DataTable
          dense
          caption="Recent payments"
          rows={payments.data.items}
          rowKey={(p) => p.id}
          onRowClick={(p) => navigate(`/payments/${p.id}`)}
          rowClassName={(p) => (now - new Date(p.created_at).getTime() < 8_000 ? "animate-[flash_2s_ease-out]" : undefined)}
          empty={
            <EmptyState title="No payments yet" action={<Link to="/payments" className="text-xs text-link">Create one</Link>}>
              Deposits and transfers show up here the moment they are accepted.
            </EmptyState>
          }
          columns={[
            { key: "id", header: "Payment", cell: (p) => <IdChip id={p.id} to={`/payments/${p.id}`} /> },
            {
              key: "route",
              header: "From → To",
              className: "w-full max-w-0 min-w-56",
              cell: (p) => (
                <span className="flex min-w-0 items-center gap-1.5 text-[13px]">
                  <AccountRef id={p.source_account_id} />
                  <ArrowRight className="size-3 shrink-0 text-ink-3" aria-hidden />
                  <AccountRef id={p.destination_account_id} />
                </span>
              ),
            },
            { key: "amount", header: "Amount", align: "right", cell: (p) => <Money amount={p.amount} currency={p.currency} /> },
            { key: "status", header: "Status", cell: (p) => <StatusBadge status={p.status} /> },
            {
              key: "time",
              header: "Time",
              align: "right",
              hideBelow: "sm",
              cell: (p) => (
                <span className="whitespace-nowrap text-ink-2" title={p.created_at}>
                  {formatRelative(p.created_at, now)}
                </span>
              ),
            },
          ]}
        />
      )}
    </Card>
  );
}

// ---------------------------------------------------------------- infrastructure
function InfrastructurePanel({ className }: { className?: string }) {
  const availability = useAvailability();
  const streams = useStreams();
  const components = availability.data?.components ?? [];
  const up = components.filter((c) => c.status === "ok").length;

  return (
    <Card
      className={className}
      title="Infrastructure"
      subtitle={
        availability.data
          ? `${up} of ${components.length} components up · probed every ${availability.data.interval_seconds} s`
          : "Services, PostgreSQL and Redis"
      }
      actions={
        <Link to="/infrastructure" className="text-xs text-link hover:underline">
          Details
        </Link>
      }
      bodyClassName="p-0"
    >
      {availability.isPending ? (
        <LoadingBlock rows={7} />
      ) : !availability.data ? (
        <ErrorState error={availability.error} onRetry={() => void availability.refetch()} />
      ) : (
        <ul className="divide-y divide-line/70">
          {components.map((c) => {
            const spec = statusSpec(c.status);
            return (
              <li key={c.name} className="flex items-center gap-3 px-4 py-2">
                <span className={clsx("size-2 shrink-0 rounded-full", TONE_DOT[spec.tone])} aria-hidden />
                <span className="min-w-0 flex-1 truncate text-[13px] text-ink">{c.label}</span>
                <span className="sr-only">{spec.label}</span>
                <span className="num w-14 text-right text-xs text-ink-2">{formatMs(c.latency_ms)}</span>
                <span className="num w-14 text-right text-xs text-ink-3" title="Availability since the gateway started">
                  {c.availability_pct === null ? "—" : `${c.availability_pct.toFixed(c.availability_pct === 100 ? 0 : 2)}%`}
                </span>
              </li>
            );
          })}
        </ul>
      )}
      {streams.data && (
        <div className="grid grid-cols-3 border-t border-line text-center">
          {[
            { label: "Events", value: formatNumber(streams.data.totals.events) },
            { label: "Consumer lag", value: formatNumber(streams.data.totals.lag) },
            { label: "Dead letters", value: formatNumber(streams.data.totals.dead_letters), bad: streams.data.totals.dead_letters > 0 },
          ].map((item) => (
            <div key={item.label} className="border-r border-line px-2 py-2.5 last:border-0">
              <div className={clsx("num text-[13px] font-semibold", item.bad ? "text-critical-ink" : "text-ink")}>{item.value}</div>
              <div className="text-[11px] text-ink-3">{item.label}</div>
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}

