import { clsx } from "clsx";
import {
  Activity,
  CircleCheck,
  Database,
  Gauge,
  Inbox,
  Layers,
  Server,
  Timer,
  TriangleExclamationPoint,
  Zap,
} from "lucide-react";
import { Bar, BarChart, BarStack, CartesianGrid, Line, LineChart, Tooltip, XAxis, YAxis } from "recharts";

import { ChartCard, ChartLegend, seriesTooltip } from "@/components/charts/parts";
import { axisProps, BAR_MAX, CHART, gridProps } from "@/components/charts/theme";
import { StreamTag } from "@/components/domain";
import { Badge, StatusBadge, statusSpec, TONE_DOT } from "@/components/ui/Badge";
import { Card, PageHeader } from "@/components/ui/Card";
import { Segmented } from "@/components/ui/controls";
import { DataTable } from "@/components/ui/DataTable";
import { Banner, ErrorState, LoadingBlock, Skeleton } from "@/components/ui/feedback";
import { StatTile } from "@/components/ui/StatTile";
import { formatMs, formatNumber, formatPercent, formatRelative, formatTime, humanize } from "@/lib/format";
import { useNow, useTitle, useUrlState } from "@/lib/hooks";
import { useAvailability, useGatewayMetrics, useStreams } from "@/lib/queries";
import type { ComponentAvailability, GatewayMetrics, StreamsReport } from "@/lib/types";

export function InfrastructurePage() {
  useTitle("Infrastructure");
  const [windowText, setWindow] = useUrlState<string>("window", "300");
  const windowSeconds = Number(windowText) || 300;
  const availability = useAvailability();
  const metrics = useGatewayMetrics(windowSeconds);
  const streams = useStreams();

  const components = availability.data?.components ?? [];
  const down = components.filter((c) => c.status === "down");

  return (
    <>
      <PageHeader
        icon={<Server className="size-5" />}
        title="Infrastructure"
        description="Health of the gateway, the six services, PostgreSQL and Redis; traffic through the gateway; and the event bus between services."
        actions={
          <Segmented
            label="Metrics window"
            value={windowText}
            onChange={setWindow}
            options={[
              { value: "300", label: "5 min" },
              { value: "900", label: "15 min" },
            ]}
          />
        }
      />
      {availability.data &&
        (down.length ? (
          <Banner tone="critical" icon={TriangleExclamationPoint} title={`${down.length} component${down.length > 1 ? "s" : ""} down`}>
            {down.map((c) => `${c.label}${c.error ? ` (${c.error})` : ""}`).join(" · ")}
          </Banner>
        ) : (
          <Banner tone="good" icon={CircleCheck} title="All systems operational">
            {components.length} components answered their last health probe.
          </Banner>
        ))}
      <Kpis components={components} metrics={metrics.data} streams={streams.data} loading={metrics.isPending || availability.isPending} />

      <h2 className="label-caps mt-6 mb-2">Components</h2>
      {availability.isPending ? (
        <LoadingBlock rows={4} />
      ) : !availability.data ? (
        <Card>
          <ErrorState error={availability.error} onRetry={() => void availability.refetch()} />
        </Card>
      ) : (
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
          {components.map((c) => (
            <ComponentCard key={c.name} component={c} interval={availability.data.interval_seconds} />
          ))}
        </div>
      )}

      <h2 className="label-caps mt-6 mb-2">Gateway traffic</h2>
      <TrafficSection metrics={metrics.data} loading={metrics.isPending} error={metrics.error} onRetry={() => void metrics.refetch()} />

      <h2 className="label-caps mt-6 mb-2">Event bus</h2>
      <StreamsSection streams={streams.data} loading={streams.isPending} error={streams.error} onRetry={() => void streams.refetch()} />
    </>
  );
}

function Kpis({
  components,
  metrics,
  streams,
  loading,
}: {
  components: ComponentAvailability[];
  metrics: GatewayMetrics | undefined;
  streams: StreamsReport | undefined;
  loading: boolean;
}) {
  const measured = components.filter((c) => c.availability_pct !== null);
  const worst = measured.length ? Math.min(...measured.map((c) => c.availability_pct!)) : null;
  const totals = metrics?.totals;
  return (
    <div className="mt-4 grid grid-cols-2 gap-4 md:grid-cols-3 xl:grid-cols-6">
      <StatTile
        label="Availability"
        icon={Activity}
        loading={loading}
        value={worst === null ? "—" : `${worst.toFixed(worst === 100 ? 0 : 2)}%`}
        context="lowest component, since start"
      />
      <StatTile label="Throughput" icon={Zap} loading={loading} value={totals ? `${totals.rps.toFixed(2)}/s` : "—"} context={`${formatNumber(totals?.requests ?? 0)} requests`} />
      <StatTile
        label="Error rate"
        icon={TriangleExclamationPoint}
        loading={loading}
        value={formatPercent(totals?.error_rate ?? null, 2)}
        context={`${formatNumber(totals?.server_errors ?? 0)} 5xx · ${formatNumber(totals?.client_errors ?? 0)} 4xx`}
      />
      <StatTile label="Latency p95" icon={Timer} loading={loading} value={formatMs(totals?.p95_ms)} context={`p50 ${formatMs(totals?.p50_ms)} · p99 ${formatMs(totals?.p99_ms)}`} />
      <StatTile
        label="Queue depth"
        icon={Layers}
        loading={!streams}
        value={formatNumber((streams?.totals.pending ?? 0) + (streams?.totals.lag ?? 0))}
        context={`${formatNumber(streams?.totals.pending ?? 0)} pending · ${formatNumber(streams?.totals.lag ?? 0)} lag`}
      />
      <StatTile
        label="Failed events"
        icon={Inbox}
        loading={!streams}
        value={formatNumber(streams?.totals.dead_letters ?? 0)}
        context="in dead-letter streams"
      />
    </div>
  );
}

function ComponentCard({ component: c, interval }: { component: ComponentAvailability; interval: number }) {
  const spec = statusSpec(c.status);
  const recent = c.history.slice(-60);
  const Icon = c.kind === "infrastructure" ? Database : Server;
  return (
    <div className="rounded-xl border border-line bg-surface p-4">
      <div className="flex items-start justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2.5">
          <div className="grid size-8 shrink-0 place-items-center rounded-lg border border-line bg-raised text-ink-2">
            <Icon className="size-4" aria-hidden />
          </div>
          <div className="min-w-0">
            <div className="truncate text-[13px] font-semibold text-ink">{c.label}</div>
            <div className="text-[11px] text-ink-3">{c.kind === "infrastructure" ? "Infrastructure" : "Service"}</div>
          </div>
        </div>
        <StatusBadge status={c.status} />
      </div>
      <dl className="mt-3 grid grid-cols-3 gap-2 text-xs">
        <div>
          <dt className="text-ink-3">Latency</dt>
          <dd className="num mt-0.5 font-medium text-ink">{formatMs(c.latency_ms)}</dd>
        </div>
        <div>
          <dt className="text-ink-3">p95</dt>
          <dd className="num mt-0.5 font-medium text-ink">{formatMs(c.p95_latency_ms)}</dd>
        </div>
        <div>
          <dt className="text-ink-3">Availability</dt>
          <dd className="num mt-0.5 font-medium text-ink">
            {c.availability_pct === null ? "—" : `${c.availability_pct.toFixed(c.availability_pct === 100 ? 0 : 2)}%`}
          </dd>
        </div>
      </dl>
      <div className="mt-3">
        <div className="flex h-6 items-end gap-px" aria-label={`Last ${recent.length} probes`} role="img">
          {recent.map((point) => (
            <span
              key={point.t}
              className={clsx("h-full min-w-0 flex-1 rounded-[1px]", point.up ? "bg-good/70" : "bg-critical")}
              title={`${formatTime(point.t)} · ${point.up ? `up, ${formatMs(point.latency_ms)}` : "down"}`}
            />
          ))}
          {recent.length === 0 && <span className="text-[11px] text-ink-3">No probes yet</span>}
        </div>
        <div className="mt-1 flex justify-between text-[10px] text-ink-3">
          <span>{recent.length ? `${Math.round((recent.length * interval) / 60)} min ago` : ""}</span>
          <span>checked {formatRelative(c.last_checked_at)}</span>
        </div>
      </div>
      {Object.keys(c.dependencies).length > 0 && (
        <div className="mt-3 flex flex-wrap gap-1.5 border-t border-line pt-3">
          {Object.entries(c.dependencies).map(([name, dep]) => (
            <Badge key={name} tone={dep.status === "ok" ? "neutral" : "critical"} title={dep.error ?? `${name}: ${formatMs(dep.latency_ms)}`}>
              <span className={clsx("size-1.5 rounded-full", TONE_DOT[statusSpec(dep.status).tone])} aria-hidden />
              {name} {formatMs(dep.latency_ms)}
            </Badge>
          ))}
        </div>
      )}
      {c.error && <p className="mt-2 text-xs text-critical-ink">{c.error}</p>}
      <span className="sr-only">{spec.label}</span>
    </div>
  );
}

function TrafficSection({
  metrics,
  loading,
  error,
  onRetry,
}: {
  metrics: GatewayMetrics | undefined;
  loading: boolean;
  error: unknown;
  onRetry: () => void;
}) {
  if (loading) return <Skeleton className="h-72" />;
  if (!metrics)
    return (
      <Card>
        <ErrorState error={error} onRetry={onRetry} />
      </Card>
    );
  const data = metrics.series.map((p) => ({
    label: formatTime(p.t),
    ok: p.requests - p.server_errors - p.client_errors,
    client: p.client_errors,
    server: p.server_errors,
    p95: p.p95_ms,
  }));
  const services = metrics.services.filter((s) => !s.internal);
  return (
    <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
      <ChartCard
        className="xl:col-span-7"
        title="Requests"
        subtitle={`Per ${metrics.bucket_seconds} s, by response class · dashboard polling excluded`}
        legend={
          <ChartLegend
            items={[
              { label: "2xx / 3xx", color: CHART.series[0] },
              { label: "4xx", color: CHART.status.warn },
              { label: "5xx", color: CHART.status.critical },
            ]}
          />
        }
        chart={
          <BarChart data={data} responsive style={{ width: "100%", height: 220 }} margin={{ top: 4, right: 4, bottom: 0, left: -8 }}>
            <CartesianGrid {...gridProps} />
            <XAxis {...axisProps} dataKey="label" minTickGap={40} interval="preserveStartEnd" />
            <YAxis {...axisProps} allowDecimals={false} width={44} />
            <Tooltip
              cursor={{ fill: CHART.cursor }}
              content={seriesTooltip({ title: (l) => String(l ?? ""), format: (v) => formatNumber(v), shape: "rect" })}
            />
            <BarStack radius={[3, 3, 0, 0]}>
              <Bar dataKey="ok" name="2xx / 3xx" fill={CHART.series[0]} maxBarSize={BAR_MAX} isAnimationActive={false} />
              <Bar dataKey="client" name="4xx" fill={CHART.status.warn} maxBarSize={BAR_MAX} isAnimationActive={false} />
              <Bar dataKey="server" name="5xx" fill={CHART.status.critical} maxBarSize={BAR_MAX} isAnimationActive={false} />
            </BarStack>
          </BarChart>
        }
      />
      <ChartCard
        className="xl:col-span-5"
        title="Latency p95"
        subtitle="Through the gateway, per bucket"
        legend={<ChartLegend items={[{ label: "p95", color: CHART.series[1], shape: "line" }]} />}
        chart={
          <LineChart data={data} responsive style={{ width: "100%", height: 220 }} margin={{ top: 4, right: 4, bottom: 0, left: -4 }}>
            <CartesianGrid {...gridProps} />
            <XAxis {...axisProps} dataKey="label" minTickGap={40} interval="preserveStartEnd" />
            <YAxis {...axisProps} width={52} tickFormatter={(v: number) => formatMs(v)} />
            <Tooltip cursor={{ stroke: CHART.axis }} content={seriesTooltip({ title: (l) => String(l ?? ""), format: (v) => formatMs(v) })} />
            <Line type="monotone" dataKey="p95" name="p95" stroke={CHART.series[1]} strokeWidth={2} dot={false} connectNulls isAnimationActive={false} />
          </LineChart>
        }
      />
      <Card className="xl:col-span-12" title="By service" subtitle="Requests routed by the gateway in this window" bodyClassName="p-0">
        <DataTable
          dense
          caption="Gateway traffic by service"
          rows={services}
          rowKey={(s) => s.service}
          empty={<p className="p-5 text-xs text-ink-3">No traffic in this window.</p>}
          columns={[
            { key: "service", header: "Route group", cell: (s) => <span className="font-medium text-ink">{s.service}</span> },
            { key: "requests", header: "Requests", align: "right", cell: (s) => formatNumber(s.requests) },
            { key: "rps", header: "Req/s", align: "right", cell: (s) => s.rps.toFixed(2) },
            { key: "errors", header: "Error rate", align: "right", cell: (s) => <span className={s.error_rate > 0.01 ? "text-critical-ink" : undefined}>{formatPercent(s.error_rate, 2)}</span> },
            { key: "p50", header: "p50", align: "right", cell: (s) => formatMs(s.p50_ms) },
            { key: "p95", header: "p95", align: "right", cell: (s) => formatMs(s.p95_ms) },
            { key: "p99", header: "p99", align: "right", cell: (s) => formatMs(s.p99_ms), hideBelow: "md" },
          ]}
        />
      </Card>
    </div>
  );
}

function StreamsSection({
  streams,
  loading,
  error,
  onRetry,
}: {
  streams: StreamsReport | undefined;
  loading: boolean;
  error: unknown;
  onRetry: () => void;
}) {
  const now = useNow(5_000);
  return (
    <Card
      title="Redis Streams"
      subtitle="One stream per producer; each consumer group tracks what it has read (lag) and what it holds unacknowledged (pending)"
      bodyClassName="p-0"
    >
      {loading ? (
        <LoadingBlock rows={6} />
      ) : !streams ? (
        <ErrorState error={error} onRetry={onRetry} />
      ) : (
        <DataTable
          caption="Event streams"
          rows={streams.streams}
          rowKey={(s) => s.stream}
          columns={[
            {
              key: "stream",
              header: "Stream",
              cell: (s) => (
                <div>
                  <StreamTag stream={s.stream} />
                  <div className="font-mono text-[11px] text-ink-3">{s.stream}</div>
                </div>
              ),
            },
            { key: "producer", header: "Producer", cell: (s) => <span className="text-ink-2">{s.producer}</span>, hideBelow: "lg" },
            { key: "length", header: "Events", align: "right", cell: (s) => formatNumber(s.length) },
            {
              key: "last",
              header: "Last event",
              hideBelow: "md",
              cell: (s) => <span className="text-xs text-ink-2">{s.last_event_at ? formatRelative(s.last_event_at, now) : "—"}</span>,
            },
            {
              key: "groups",
              header: "Consumer groups · pending / lag",
              cell: (s) =>
                s.groups.length ? (
                  <ul className="space-y-0.5">
                    {s.groups.map((g) => (
                      <li key={g.name} className="flex items-center gap-2 text-xs">
                        <span className="text-ink-2">{humanize(g.name.replace(/-service$/, ""))}</span>
                        <span className={clsx("num", g.pending || g.lag ? "text-warn" : "text-ink-3")}>
                          {formatNumber(g.pending)} / {g.lag === null ? "?" : formatNumber(g.lag)}
                        </span>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <span className="text-xs text-ink-3">no consumers</span>
                ),
            },
            {
              key: "dlq",
              header: "Dead letters",
              align: "right",
              cell: (s) => (
                <span className={s.dead_letter_length ? "font-semibold text-critical-ink" : "text-ink-3"}>{formatNumber(s.dead_letter_length)}</span>
              ),
            },
          ]}
        />
      )}
      {streams && (
        <div className="flex flex-wrap gap-x-6 gap-y-1 border-t border-line px-4 py-2.5 text-xs text-ink-3">
          <span>
            <Gauge className="mr-1 inline size-3.5" aria-hidden />
            {formatNumber(streams.totals.events)} events retained
          </span>
          <span>checked {formatTime(streams.checked_at)}</span>
        </div>
      )}
    </Card>
  );
}
