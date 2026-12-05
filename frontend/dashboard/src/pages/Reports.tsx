import { CircleCheck, CircleX, Download, FileText, Landmark, Scale } from "lucide-react";
import type { ReactNode } from "react";

import { BarList, StatusLegend, StatusVolumeChart } from "@/components/charts/charts";
import { CHART } from "@/components/charts/theme";
import { KindBadge } from "@/components/domain";
import { Badge, StatusBadge } from "@/components/ui/Badge";
import { Card, PageHeader } from "@/components/ui/Card";
import { Button } from "@/components/ui/controls";
import { DataTable } from "@/components/ui/DataTable";
import { Banner, ErrorState, LoadingBlock } from "@/components/ui/feedback";
import { downloadCsv, toCsv } from "@/lib/csv";
import { formatDateTime, formatMoney, formatMs, formatNumber, formatPercent, humanize } from "@/lib/format";
import { useTitle } from "@/lib/hooks";
import { useAvailability, useLedgerSummary, usePaymentStats } from "@/lib/queries";
import { useSettings } from "@/lib/settings";
import { rollup } from "@/lib/stats";
import type { Currency, LedgerSummaryRow, PaymentKind, PaymentStats, SeriesPoint, StatsBucket, StatusTotal } from "@/lib/types";

export function ReportsPage() {
  useTitle("Reports");
  const daily = usePaymentStats(24 * 30, "day");
  const monthly = usePaymentStats(24 * 366, "month");
  const { defaultCurrency } = useSettings();
  const today = new Date().toISOString().slice(0, 10);

  return (
    <>
      <PageHeader
        icon={<FileText className="size-5" />}
        title="Reports"
        description="Daily and monthly volume, outcome ratios, settlement latency and the payments-to-ledger reconciliation. Every table exports to CSV."
      />
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <VolumeReport
          className="xl:col-span-12"
          title="Daily volume · last 30 days"
          query={daily}
          bucket="day"
          currency={defaultCurrency}
          filename={`dftps-daily-volume-${today}.csv`}
        />
        <RatiosCard className="xl:col-span-6" stats={daily.data} />
        <LatencyCard className="xl:col-span-6" stats={daily.data} />
        <VolumeReport
          className="xl:col-span-12"
          title="Monthly volume · last 12 months"
          query={monthly}
          bucket="month"
          currency={defaultCurrency}
          filename={`dftps-monthly-volume-${today}.csv`}
          chart={false}
        />
        <ReconciliationCard className="xl:col-span-8" stats={monthly.data} filename={`dftps-reconciliation-${today}.csv`} />
        <SettlementCard className="xl:col-span-4" />
      </div>
    </>
  );
}

function CsvButton({ onClick, disabled }: { onClick: () => void; disabled?: boolean }) {
  return (
    <Button size="sm" icon={Download} onClick={onClick} disabled={disabled}>
      CSV
    </Button>
  );
}

function successRate(p: SeriesPoint): number | null {
  const decided = p.completed + p.declined;
  return decided ? p.completed / decided : null;
}

function bucketLabel(iso: string, bucket: StatsBucket): string {
  const d = new Date(iso);
  return bucket === "month"
    ? d.toLocaleDateString("en-GB", { month: "long", year: "numeric", timeZone: "UTC" })
    : d.toLocaleDateString("en-GB", { weekday: "short", day: "2-digit", month: "short", year: "numeric", timeZone: "UTC" });
}

function VolumeReport({
  title,
  query,
  bucket,
  currency,
  filename,
  className,
  chart = true,
}: {
  title: string;
  query: { data: PaymentStats | undefined; isPending: boolean; error: unknown; refetch: () => unknown };
  bucket: StatsBucket;
  currency: Currency;
  filename: string;
  className?: string;
  chart?: boolean;
}) {
  const rows = [...(query.data?.series ?? [])].reverse();
  const exportCsv = () =>
    downloadCsv(
      filename,
      toCsv(
        ["period_start_utc", "payments", "completed", "declined", "pending", "transfers", "deposits", "success_rate", `completed_value_${currency}_minor`, "latency_p50_ms", "latency_p95_ms"],
        rows.map((p) => [
          p.bucket_start,
          p.payments,
          p.completed,
          p.declined,
          p.pending,
          p.transfers,
          p.deposits,
          successRate(p)?.toFixed(4),
          p.completed_amount[currency] ?? 0,
          p.latency_p50_ms,
          p.latency_p95_ms,
        ]),
      ),
    );

  return (
    <Card
      className={className}
      title={title}
      subtitle={`UTC periods · values in ${currency} · generated ${formatDateTime(query.data?.generated_at)}`}
      actions={<CsvButton onClick={exportCsv} disabled={!rows.length} />}
      bodyClassName="p-0"
    >
      {query.isPending ? (
        <LoadingBlock rows={6} />
      ) : !query.data ? (
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      ) : (
        <>
          {chart && (
            <div className="border-b border-line p-4">
              <StatusLegend />
              <div className="mt-3">
                <StatusVolumeChart series={query.data.series} bucket={bucket} height={200} />
              </div>
            </div>
          )}
          <div className="max-h-96 overflow-y-auto">
            <DataTable
              dense
              caption={title}
              rows={rows}
              rowKey={(p) => p.bucket_start}
              rowClassName={(p) => (p.payments === 0 ? "text-ink-3" : undefined)}
              columns={[
                { key: "period", header: bucket === "month" ? "Month" : "Day", cell: (p) => bucketLabel(p.bucket_start, bucket) },
                { key: "payments", header: "Payments", align: "right", cell: (p) => formatNumber(p.payments) },
                { key: "completed", header: "Completed", align: "right", cell: (p) => formatNumber(p.completed) },
                { key: "declined", header: "Declined", align: "right", cell: (p) => formatNumber(p.declined) },
                { key: "pending", header: "Pending", align: "right", cell: (p) => formatNumber(p.pending), hideBelow: "md" },
                { key: "rate", header: "Success", align: "right", cell: (p) => formatPercent(successRate(p)) },
                { key: "value", header: `Value (${currency})`, align: "right", cell: (p) => formatMoney(p.completed_amount[currency] ?? 0, currency) },
                { key: "p50", header: "p50", align: "right", cell: (p) => formatMs(p.latency_p50_ms), hideBelow: "lg" },
                { key: "p95", header: "p95", align: "right", cell: (p) => formatMs(p.latency_p95_ms), hideBelow: "lg" },
              ]}
            />
          </div>
        </>
      )}
    </Card>
  );
}

function RatiosCard({ stats, className }: { stats: PaymentStats | undefined; className?: string }) {
  const totals = stats ? rollup(stats.window_totals) : null;
  const transfers = stats?.window_totals.filter((t) => t.kind === "TRANSFER").reduce((acc, t) => acc + t.payments, 0) ?? 0;
  const declined = totals?.declined ?? 0;
  return (
    <Card className={className} title="Ratios · last 30 days" subtitle="Outcome and mix of all payments in the window">
      {!stats || !totals ? (
        <LoadingBlock rows={4} className="p-0" />
      ) : (
        <>
          <dl className="grid grid-cols-3 gap-3">
            <Ratio label="Success rate" value={formatPercent(totals.successRate)} note="completed / decided" />
            <Ratio label="Decline rate" value={formatPercent(totals.successRate === null ? null : 1 - totals.successRate)} note="declined / decided" />
            <Ratio label="Transfer share" value={formatPercent(totals.payments ? transfers / totals.payments : null)} note="vs deposits" />
          </dl>
          <div className="label-caps mt-5 mb-2">Declines by reason</div>
          <BarList
            color={CHART.status.critical}
            format={(v) => `${formatNumber(v)}`}
            items={stats.decline_reasons.map((r) => ({
              key: r.reason,
              label: humanize(r.reason),
              value: r.payments,
              detail: formatPercent(declined ? r.payments / declined : null),
            }))}
            empty={<p className="text-xs text-ink-3">No declines.</p>}
          />
        </>
      )}
    </Card>
  );
}

function Ratio({ label, value, note }: { label: string; value: ReactNode; note: string }) {
  return (
    <div className="rounded-lg border border-line bg-page/60 p-3">
      <dt className="text-xs text-ink-3">{label}</dt>
      <dd className="mt-1 text-xl font-semibold text-ink">{value}</dd>
      <dd className="text-[11px] text-ink-3">{note}</dd>
    </div>
  );
}

function LatencyCard({ stats, className }: { stats: PaymentStats | undefined; className?: string }) {
  const l = stats?.latency;
  return (
    <Card className={className} title="Settlement latency · last 30 days" subtitle="Time from payment created to completed or declined">
      {!l ? (
        <LoadingBlock rows={4} className="p-0" />
      ) : (
        <>
          <dl className="grid grid-cols-4 gap-3">
            <Ratio label="p50" value={formatMs(l.p50_ms)} note="median" />
            <Ratio label="p95" value={formatMs(l.p95_ms)} note="1 in 20 slower" />
            <Ratio label="p99" value={formatMs(l.p99_ms)} note="1 in 100 slower" />
            <Ratio label="Max" value={formatMs(l.max_ms)} note="slowest" />
          </dl>
          <p className="mt-4 text-xs text-ink-3">
            {formatNumber(l.samples)} settled payments. The path is payment-service → Redis Streams → ledger-service →
            Redis Streams → payment-service; risk scoring runs in parallel and never adds to it in shadow mode.
          </p>
        </>
      )}
    </Card>
  );
}

interface ReconRow {
  key: string;
  currency: Currency;
  kind: PaymentKind;
  completed: StatusTotal | undefined;
  posted: LedgerSummaryRow | undefined;
  declined: StatusTotal | undefined;
  rejected: LedgerSummaryRow | undefined;
  matches: boolean;
}

/** Completed payments must equal posted ledger transactions, by count and amount. */
function reconcile(totals: readonly StatusTotal[], ledger: readonly LedgerSummaryRow[]): ReconRow[] {
  const keys = new Set([...totals.map((t) => `${t.currency}|${t.kind}`), ...ledger.map((r) => `${r.currency}|${r.kind}`)]);
  return [...keys].sort().map((key) => {
    const [currency, kind] = key.split("|") as [Currency, PaymentKind];
    const completed = totals.find((t) => t.currency === currency && t.kind === kind && t.status === "COMPLETED");
    const declined = totals.find((t) => t.currency === currency && t.kind === kind && t.status === "DECLINED");
    const posted = ledger.find((r) => r.currency === currency && r.kind === kind && r.status === "POSTED");
    const rejected = ledger.find((r) => r.currency === currency && r.kind === kind && r.status === "REJECTED");
    const matches =
      (completed?.payments ?? 0) === (posted?.transactions ?? 0) && (completed?.amount ?? 0) === (posted?.amount ?? 0);
    return { key, currency, kind, completed, posted, declined, rejected, matches };
  });
}

function ReconciliationCard({ stats, filename, className }: { stats: PaymentStats | undefined; filename: string; className?: string }) {
  const ledger = useLedgerSummary();
  // Payments against their ledger transactions; exchange activity reconciles with
  // Binance instead, on the Exchange page.
  const paymentRows = ledger.data?.items.filter((r) => r.kind === "TRANSFER" || r.kind === "DEPOSIT") ?? [];
  const rows = stats && ledger.data ? reconcile(stats.totals, paymentRows) : [];
  const allMatch = rows.every((r) => r.matches);
  const pending = stats ? rollup(stats.totals).pending : 0;

  const exportCsv = () =>
    downloadCsv(
      filename,
      toCsv(
        ["currency", "kind", "payments_completed", "payments_completed_amount_minor", "ledger_posted", "ledger_posted_amount_minor", "payments_declined", "ledger_rejected", "matches"],
        rows.map((r) => [
          r.currency,
          r.kind,
          r.completed?.payments ?? 0,
          r.completed?.amount ?? 0,
          r.posted?.transactions ?? 0,
          r.posted?.amount ?? 0,
          r.declined?.payments ?? 0,
          r.rejected?.transactions ?? 0,
          r.matches ? "yes" : "no",
        ]),
      ),
    );

  return (
    <Card
      className={className}
      title="Reconciliation · payments vs ledger"
      subtitle="All time. Every completed payment must have exactly one posted ledger transaction for the same amount."
      actions={<CsvButton onClick={exportCsv} disabled={!rows.length} />}
      bodyClassName="p-0"
    >
      {!stats || ledger.isPending ? (
        <LoadingBlock rows={4} />
      ) : !ledger.data ? (
        <ErrorState error={ledger.error} onRetry={() => void ledger.refetch()} />
      ) : (
        <>
          <div className="p-4 pb-0">
            {allMatch ? (
              <Banner tone="good" icon={Scale} title="Payments and ledger agree">
                Counts and amounts match for every currency and payment type.
                {pending > 0 && ` ${pending} payment(s) still pending are excluded.`}
              </Banner>
            ) : (
              <Banner tone="critical" icon={Scale} title="Mismatch between payments and ledger">
                {pending > 0
                  ? `${pending} payment(s) are pending: a payment completes a moment after its ledger posting, so re-check in a few seconds. `
                  : "Investigate the rows marked below. "}
                On a development stack, the ledger database integration tests post transactions with no payment behind
                them, and they show up here.
              </Banner>
            )}
          </div>
          <DataTable
            dense
            caption="Reconciliation"
            rows={rows}
            rowKey={(r) => r.key}
            columns={[
              { key: "currency", header: "Currency", cell: (r) => r.currency },
              { key: "kind", header: "Type", cell: (r) => <KindBadge kind={r.kind} /> },
              {
                key: "pc",
                header: "Completed payments",
                align: "right",
                cell: (r) => <CountValue count={r.completed?.payments ?? 0} amount={r.completed?.amount ?? 0} currency={r.currency} />,
              },
              {
                key: "lp",
                header: "Posted to ledger",
                align: "right",
                cell: (r) => <CountValue count={r.posted?.transactions ?? 0} amount={r.posted?.amount ?? 0} currency={r.currency} />,
              },
              {
                key: "dr",
                header: "Declined / rejected",
                align: "right",
                hideBelow: "lg",
                cell: (r) => `${formatNumber(r.declined?.payments ?? 0)} / ${formatNumber(r.rejected?.transactions ?? 0)}`,
              },
              {
                key: "match",
                header: "Result",
                cell: (r) =>
                  r.matches ? (
                    <Badge tone="good" icon={CircleCheck}>
                      Match
                    </Badge>
                  ) : (
                    <Badge tone="critical" icon={CircleX}>
                      Mismatch
                    </Badge>
                  ),
              },
            ]}
          />
          <p className="border-t border-line px-4 py-2.5 text-xs text-ink-3">
            Payments declined at intake (e.g. from a frozen account) never reach the ledger, so declined can exceed rejected.
          </p>
        </>
      )}
    </Card>
  );
}

/** A count over its value: the two things a reconciliation compares, in one cell. */
function CountValue({ count, amount, currency }: { count: number; amount: number; currency: string }) {
  return (
    <span className="flex flex-col items-end">
      <span className="num text-ink">{formatNumber(count)}</span>
      <span className="num text-[11px] whitespace-nowrap text-ink-3">{formatMoney(amount, currency)}</span>
    </span>
  );
}

function SettlementCard({ className }: { className?: string }) {
  const availability = useAvailability();
  const service = availability.data?.components.find((c) => c.name === "settlement-service");
  return (
    <Card className={className} title="Settlement" subtitle="Batching and netting with external banks">
      <div className="flex items-center gap-3">
        <div className="grid size-10 place-items-center rounded-lg border border-line bg-raised text-ink-2">
          <Landmark className="size-5" aria-hidden />
        </div>
        <div>
          <div className="text-[13px] font-medium text-ink">settlement-service</div>
          {service ? <StatusBadge status={service.status} /> : <span className="text-xs text-ink-3">checking…</span>}
        </div>
      </div>
      <p className="mt-4 text-[13px] text-ink-2">
        Not built yet. The service runs and answers health checks, but settlement batches arrive in a later phase.
      </p>
      <ul className="mt-3 space-y-1.5 text-xs text-ink-3">
        <li>· End-of-day batches per currency, netted per counterparty bank</li>
        <li>· A settlement report per batch, reconciled against the ledger like the table beside this card</li>
        <li>· Its own events on a dfps.settlement stream</li>
      </ul>
    </Card>
  );
}
