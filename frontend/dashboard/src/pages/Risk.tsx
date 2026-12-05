import { clsx } from "clsx";
import { Brain, Eye, ScanSearch, ShieldCheck, ShieldExclamationPoint, TriangleExclamationPoint } from "lucide-react";
import { useState } from "react";
import { Bar, BarChart, CartesianGrid, Cell, Tooltip, XAxis, YAxis } from "recharts";

import { BarList } from "@/components/charts/charts";
import { ChartCard, ChartLegend, seriesTooltip } from "@/components/charts/parts";
import { axisProps, BAR_RADIUS, CHART, gridProps } from "@/components/charts/theme";
import { AccountRef, Money, RiskScore } from "@/components/domain";
import { StatusBadge } from "@/components/ui/Badge";
import { Card, PageHeader } from "@/components/ui/Card";
import { IdChip, Pagination, Segmented } from "@/components/ui/controls";
import { DataTable } from "@/components/ui/DataTable";
import { Banner, EmptyState, ErrorState, LoadingBlock, Skeleton } from "@/components/ui/feedback";
import { StatTile } from "@/components/ui/StatTile";
import { formatDateTime, formatNumber, formatPercent, formatScore, formatTime, humanize } from "@/lib/format";
import { useTitle, useUrlState } from "@/lib/hooks";
import { useRiskAssessments, useRiskRules, useRiskSummary } from "@/lib/queries";
import type { Assessment, RiskLevel, RiskSummary } from "@/lib/types";

const RISK_WINDOWS = [
  { value: "24", label: "24h" },
  { value: "168", label: "7d" },
  { value: "720", label: "30d" },
] as const;

const LEVEL_COLORS: Record<RiskLevel, string> = {
  LOW: CHART.status.good,
  MEDIUM: CHART.status.warn,
  HIGH: CHART.status.critical,
};

const PAGE = 15;

export function RiskPage() {
  useTitle("Risk Engine");
  const [hoursText, setHours] = useUrlState<string>("hours", "24");
  const hours = Number(hoursText) || 24;
  const summary = useRiskSummary(hours);
  const label = RISK_WINDOWS.find((w) => w.value === hoursText)?.label ?? `${hours}h`;

  return (
    <>
      <PageHeader
        icon={<ScanSearch className="size-5" />}
        title="Risk Engine"
        description="Every payment is scored as it is created. High and medium scores are flagged for manual review."
        actions={
          <Segmented
            label="Time window"
            value={hoursText}
            onChange={setHours}
            options={RISK_WINDOWS.map((w) => ({ value: w.value, label: w.label }))}
          />
        }
      />
      <Banner
        tone="accent"
        icon={Eye}
        title={`Shadow mode${summary.data ? ` · ${summary.data.model.version} (${summary.data.model.kind})` : ""}`}
      >
        Scores and recommendations are recorded but never block a payment. The rules engine is the baseline a PyTorch
        model will be measured against before it is allowed to act.
      </Banner>
      <RiskKpis summary={summary.data} loading={summary.isPending} label={label} />
      <div className="mt-4 grid grid-cols-1 gap-4 xl:grid-cols-12">
        <ScoreHistogram className="xl:col-span-7" summary={summary.data} loading={summary.isPending} />
        <Card className="xl:col-span-5" title={`Rule hits · ${label}`} subtitle="How often each rule contributed to a score">
          {summary.isPending ? (
            <Skeleton className="h-40" />
          ) : (
            <BarList
              items={(summary.data?.rule_hits ?? []).map((r) => ({
                key: r.code,
                label: <span className="font-mono text-[12px]">{r.code}</span>,
                value: r.hits,
              }))}
              empty={<p className="py-6 text-center text-xs text-ink-3">No rule fired in this window.</p>}
            />
          )}
          {summary.data && <OutcomesTable summary={summary.data} />}
        </Card>
        <AlertsSection />
        <RulesCard />
      </div>
    </>
  );
}

function RiskKpis({ summary, loading, label }: { summary: RiskSummary | undefined; loading: boolean; label: string }) {
  const levels = summary?.by_level ?? {};
  const flagged = (levels.MEDIUM ?? 0) + (levels.HIGH ?? 0);
  const assessed = summary?.assessed ?? 0;
  return (
    <div className="mt-4 grid grid-cols-2 gap-4 lg:grid-cols-4">
      <StatTile label={`Assessed · ${label}`} icon={ScanSearch} loading={loading} value={formatNumber(assessed)} context="payments scored" />
      <StatTile
        label="Flagged for review"
        icon={TriangleExclamationPoint}
        loading={loading}
        value={formatNumber(flagged)}
        context={`${formatPercent(assessed ? flagged / assessed : null)} of assessed · ${formatNumber(levels.MEDIUM ?? 0)} medium`}
      />
      <StatTile
        label="High risk"
        icon={ShieldExclamationPoint}
        loading={loading}
        value={formatNumber(levels.HIGH ?? 0)}
        context={summary ? `score ≥ ${summary.model.high_threshold}` : undefined}
      />
      <StatTile
        label="Model"
        icon={Brain}
        loading={loading}
        value={summary?.model.version ?? "—"}
        context={summary ? `medium ≥ ${summary.model.medium_threshold} · high ≥ ${summary.model.high_threshold}` : undefined}
      />
    </div>
  );
}

function levelFor(score: number, model: RiskSummary["model"]): RiskLevel {
  return score >= model.high_threshold ? "HIGH" : score >= model.medium_threshold ? "MEDIUM" : "LOW";
}

function ScoreHistogram({ summary, loading, className }: { summary: RiskSummary | undefined; loading: boolean; className?: string }) {
  const data = (summary?.score_histogram ?? []).map((b) => ({
    label: b.lower.toFixed(1),
    range: `${b.lower.toFixed(1)} – ${(b.lower + 0.1).toFixed(1)}`,
    assessments: b.assessments,
    level: summary ? levelFor(b.lower + 0.0001, summary.model) : "LOW",
  }));
  return (
    <ChartCard
      className={className}
      title="Score distribution"
      subtitle="Assessments per score band, colored by the level the band maps to"
      legend={
        <ChartLegend
          items={(["LOW", "MEDIUM", "HIGH"] as const).map((level) => ({
            label: humanize(level),
            color: LEVEL_COLORS[level],
          }))}
        />
      }
      chart={
        loading ? (
          <Skeleton className="h-[240px]" />
        ) : (
          <BarChart data={data} responsive style={{ width: "100%", height: 240 }} margin={{ top: 4, right: 4, bottom: 0, left: -8 }}>
            <CartesianGrid {...gridProps} />
            <XAxis {...axisProps} dataKey="label" />
            <YAxis {...axisProps} allowDecimals={false} width={44} />
            <Tooltip
              cursor={{ fill: CHART.cursor }}
              content={seriesTooltip({
                title: (_, d) => `Score ${String(d?.range ?? "")} · ${humanize(String(d?.level ?? ""))}`,
                format: (v) => formatNumber(v),
                shape: "rect",
              })}
            />
            <Bar dataKey="assessments" name="Assessments" radius={BAR_RADIUS} maxBarSize={40} isAnimationActive={false}>
              {data.map((d) => (
                <Cell key={d.label} fill={LEVEL_COLORS[d.level]} />
              ))}
            </Bar>
          </BarChart>
        )
      }
      table={
        <DataTable
          dense
          caption="Score distribution"
          rows={data}
          rowKey={(d) => d.label}
          columns={[
            { key: "range", header: "Score band", cell: (d) => d.range },
            { key: "level", header: "Level", cell: (d) => <StatusBadge status={d.level} /> },
            { key: "n", header: "Assessments", align: "right", cell: (d) => formatNumber(d.assessments) },
          ]}
        />
      }
    />
  );
}

/** Does the level predict the outcome? Declines by level, for the same window. */
function OutcomesTable({ summary }: { summary: RiskSummary }) {
  const levels: RiskLevel[] = ["LOW", "MEDIUM", "HIGH"];
  const rows = levels.map((level) => {
    const of = (status: string) =>
      summary.outcomes.filter((o) => o.level === level && o.status === status).reduce((acc, o) => acc + o.assessments, 0);
    const completed = of("COMPLETED");
    const declined = of("DECLINED");
    const pending = summary.outcomes.filter((o) => o.level === level).reduce((acc, o) => acc + o.assessments, 0) - completed - declined;
    return { level, completed, declined, pending, rate: completed + declined ? declined / (completed + declined) : null };
  });
  return (
    <div className="mt-5 border-t border-line pt-4">
      <div className="label-caps mb-2">Outcome by level</div>
      <table className="w-full text-[13px]">
        <thead>
          <tr className="text-[11px] text-ink-3">
            <th scope="col" className="pb-1.5 text-left font-medium">Level</th>
            <th scope="col" className="pb-1.5 text-right font-medium">Completed</th>
            <th scope="col" className="pb-1.5 text-right font-medium">Declined</th>
            <th scope="col" className="pb-1.5 text-right font-medium">Decline rate</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.level} className="border-t border-line/60">
              <td className="py-1.5">
                <StatusBadge status={r.level} />
              </td>
              <td className="num py-1.5 text-right">{formatNumber(r.completed)}</td>
              <td className="num py-1.5 text-right">{formatNumber(r.declined)}</td>
              <td className="num py-1.5 text-right text-ink-2">{formatPercent(r.rate)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function AlertsSection() {
  const [filter, setFilter] = useUrlState<"flagged" | "HIGH" | "MEDIUM" | "all">("alerts", "flagged");
  const [offsetText, setOffset] = useUrlState<string>("offset", "0");
  const offset = Number(offsetText) || 0;
  const alerts = useRiskAssessments({
    level: filter === "HIGH" || filter === "MEDIUM" ? filter : undefined,
    min_score: filter === "flagged" ? 0.4 : undefined,
    limit: PAGE,
    offset,
  });
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const items = alerts.data?.items ?? [];
  const selected = items.find((a) => a.payment_id === selectedId) ?? items[0];

  return (
    <>
      <Card
        className="xl:col-span-8"
        title="Alerts"
        subtitle="Newest first. Select one to see why it scored as it did."
        bodyClassName="p-0"
        actions={
          <Segmented
            size="sm"
            label="Alert filter"
            value={filter}
            onChange={setFilter}
            options={[
              { value: "flagged", label: "Flagged" },
              { value: "HIGH", label: "High" },
              { value: "MEDIUM", label: "Medium" },
              { value: "all", label: "All" },
            ]}
          />
        }
      >
        {alerts.isPending ? (
          <LoadingBlock rows={8} />
        ) : !alerts.data ? (
          <ErrorState error={alerts.error} onRetry={() => void alerts.refetch()} />
        ) : (
          <>
            <DataTable
              dense
              caption="Risk alerts"
              stale={alerts.isPlaceholderData}
              rows={items}
              rowKey={(a) => a.payment_id}
              onRowClick={(a) => setSelectedId(a.payment_id)}
              rowClassName={(a) => (a.payment_id === selected?.payment_id ? "bg-accent/[0.07]" : undefined)}
              empty={
                <EmptyState icon={ShieldCheck} title="No alerts">
                  No payment in this filter. Large amounts and bursts of transfers raise the score.
                </EmptyState>
              }
              columns={[
                {
                  key: "time",
                  header: "Assessed",
                  cell: (a) => (
                    <span className="num text-xs whitespace-nowrap text-ink-2" title={formatDateTime(a.assessed_at)}>
                      {formatTime(a.assessed_at)}
                    </span>
                  ),
                },
                { key: "payer", header: "Payer", cell: (a) => <AccountRef id={a.actor_account_id} className="max-w-36" />, hideBelow: "lg" },
                { key: "amount", header: "Amount", align: "right", cell: (a) => <Money amount={a.amount} currency={a.currency} /> },
                { key: "score", header: "Score", cell: (a) => <RiskScore score={a.score} level={a.level} /> },
                { key: "level", header: "Level", cell: (a) => <StatusBadge status={a.level} /> },
                {
                  key: "reasons",
                  header: "Reasons",
                  hideBelow: "md",
                  cell: (a) => <span className="font-mono text-[11px] text-ink-2">{a.rules.map((r) => r.code).join(", ") || "—"}</span>,
                },
                {
                  key: "outcome",
                  header: "Outcome",
                  hideBelow: "2xl",
                  cell: (a) => (a.outcome ? <StatusBadge status={a.outcome.status} /> : <span className="text-ink-3">—</span>),
                },
              ]}
            />
            <Pagination
              offset={offset}
              limit={PAGE}
              count={items.length}
              total={alerts.data.total}
              onChange={(next) => setOffset(String(next))}
            />
          </>
        )}
      </Card>
      <AnalysisPanel className="xl:col-span-4" assessment={selected} />
    </>
  );
}

/**
 * Split a noisy-OR score among its rules: 1 - Π(1 - w) = 1 - exp(-Σ h) with
 * h = -ln(1 - w), so each rule's share of the score is proportional to its h.
 */
function contributions(a: Assessment): { code: string; share: number }[] {
  const hazards = a.rules.map((r) => ({ code: r.code, h: -Math.log(Math.max(1e-9, 1 - Math.min(r.weight, 0.999999))) }));
  const total = hazards.reduce((acc, r) => acc + r.h, 0);
  return hazards.map((r) => ({ code: r.code, share: total ? (a.score * r.h) / total : 0 }));
}

function AnalysisPanel({ assessment: a, className }: { assessment: Assessment | undefined; className?: string }) {
  return (
    <Card className={clsx("self-start", className)} title="Risk analysis" subtitle={a ? `Payment ${a.payment_id.slice(0, 8)}` : "Select an alert"}>
      {!a ? (
        <EmptyState icon={ScanSearch} title="Nothing selected" className="py-6" />
      ) : (
        <div className="space-y-5">
          <div className="flex items-end justify-between gap-3">
            <div>
              <div className="label-caps">Risk score</div>
              <div className="mt-1 text-[32px] leading-none font-semibold text-ink">{formatScore(a.score)}</div>
            </div>
            <StatusBadge status={a.level} label={`${humanize(a.level)} risk`} />
          </div>
          <div>
            <div className="label-caps mb-2">Why: rule contributions</div>
            {a.rules.length ? (
              <>
                <div className="flex h-2.5 gap-0.5 overflow-hidden rounded-full bg-raised" aria-hidden>
                  {contributions(a).map((c, index) => (
                    <div
                      key={c.code}
                      style={{ width: `${c.share * 100}%`, background: CHART.series[index % CHART.series.length] }}
                      title={`${c.code}: ${formatScore(c.share)} of the ${formatScore(a.score)} score`}
                    />
                  ))}
                </div>
                <p className="mt-1.5 text-[11px] text-ink-3">
                  Bar length is the score; each rule's share is its part of 1 − Π(1 − w).
                </p>
                <ul className="mt-3 space-y-2.5">
                  {a.rules.map((rule, index) => (
                    <li key={rule.code} className="text-xs">
                      <div className="flex items-center justify-between gap-2">
                        <span className="flex items-center gap-1.5 font-mono text-[12px] text-ink">
                          <span className="size-2.5 rounded-[2px]" style={{ background: CHART.series[index % CHART.series.length] }} aria-hidden />
                          {rule.code}
                        </span>
                        <span className="num text-ink-2">+{rule.weight.toFixed(2)}</span>
                      </div>
                      <p className="mt-0.5 text-ink-3">{rule.detail}</p>
                    </li>
                  ))}
                </ul>
              </>
            ) : (
              <p className="text-xs text-ink-3">No rule fired: score 0.</p>
            )}
          </div>
          <div className="rounded-lg border border-line bg-page/60 p-3">
            <div className="label-caps mb-1">Recommendation</div>
            <p className="text-[13px] font-medium text-ink">{a.recommendation}</p>
            <p className="mt-1 text-xs text-ink-3">
              {a.shadow_mode ? "Advisory only (shadow mode)." : "Enforced."} Outcome:{" "}
              {a.outcome ? `${humanize(a.outcome.status)}${a.outcome.reason ? `, ${humanize(a.outcome.reason)}` : ""}` : "pending"}
            </p>
          </div>
          {Object.keys(a.features).length > 0 && (
            <div>
              <div className="label-caps mb-1.5">Features seen by the model</div>
              <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-xs">
                {Object.entries(a.features).map(([key, value]) => (
                  <div key={key} className="contents">
                    <dt className="font-mono text-ink-3">{key}</dt>
                    <dd className="num truncate text-right text-ink-2">{typeof value === "object" ? JSON.stringify(value) : String(value)}</dd>
                  </div>
                ))}
              </dl>
            </div>
          )}
          <div className="flex items-center justify-between text-xs text-ink-3">
            <span>
              payer <AccountRef id={a.actor_account_id} />
            </span>
            <IdChip id={a.payment_id} to={`/payments/${a.payment_id}`} />
          </div>
        </div>
      )}
    </Card>
  );
}

function RulesCard() {
  const rules = useRiskRules();
  return (
    <Card className="xl:col-span-12" title="Rules" subtitle="Each rule that fires adds its weight w; weights combine as 1 − Π(1 − w), so the score never exceeds 1" bodyClassName="p-0">
      {rules.isPending ? (
        <LoadingBlock rows={4} />
      ) : !rules.data ? (
        <ErrorState error={rules.error} onRetry={() => void rules.refetch()} />
      ) : (
        <DataTable
          caption="Risk rules"
          rows={rules.data}
          rowKey={(r) => r.code}
          columns={[
            { key: "code", header: "Rule", cell: (r) => <span className="font-mono text-[12px] text-ink">{r.code}</span> },
            { key: "weight", header: "Weight", align: "right", cell: (r) => `+${r.weight.toFixed(2)}` },
            { key: "applies", header: "Applies to", cell: (r) => <span className="text-ink-2">{r.applies_to.map(humanize).join(", ")}</span> },
            { key: "description", header: "What it checks", cell: (r) => <span className="text-ink-2">{r.description}</span> },
          ]}
        />
      )}
    </Card>
  );
}
