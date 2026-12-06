/**
 * The Binance mirror: what the exchange-service reads from Binance (read-only),
 * what it has posted to the ledger, and whether the two agree.
 */
import { clsx } from "clsx";
import {
  ArrowDownToLine,
  ArrowUpFromLine,
  Coins,
  FlaskConical,
  History,
  KeyRound,
  Lock,
  Radio,
  RefreshCw,
  RotateCcw,
  Scale,
  ShieldCheck,
  TriangleExclamationPoint,
} from "lucide-react";
import { Link } from "react-router";

import { StatusBadge, StatusDot } from "@/components/ui/Badge";
import { Card, PageHeader } from "@/components/ui/Card";
import { Button, IdChip, Pagination, Segmented } from "@/components/ui/controls";
import { DataTable } from "@/components/ui/DataTable";
import { Banner, EmptyState, ErrorState, LoadingBlock } from "@/components/ui/feedback";
import { StatTile } from "@/components/ui/StatTile";
import { ApiError } from "@/lib/api";
import { formatDayTime, formatMinor, formatNumber, formatQuantity, formatRelative, humanize, shortId } from "@/lib/format";
import { useTitle, useUrlState } from "@/lib/hooks";
import {
  useExchangeBalances,
  useExchangeDeposits,
  useExchangeRebaseline,
  useExchangeReconciliation,
  useExchangeStatus,
  useExchangeSync,
  useExchangeSyncRuns,
  useExchangeTrades,
  useExchangeWithdrawals,
} from "@/lib/queries";
import type { AssetLine, ExchangeBalance, ExchangeStatus, Quantity } from "@/lib/types";

const PAGE = 20;

function Qty({ value, asset, className }: { value: Quantity; asset?: string; className?: string }) {
  return (
    <span className={clsx("num whitespace-nowrap", className)}>
      {formatQuantity(value)}
      {asset && <span className="ml-1 text-[11px] text-ink-3">{asset}</span>}
    </span>
  );
}

export function ExchangePage() {
  useTitle("Exchange");
  const status = useExchangeStatus();
  const data = status.data;
  const syncing = Boolean(data?.sync);

  return (
    <>
      <PageHeader
        icon={<Coins className="size-5" />}
        title="Exchange"
        description="A Binance Spot account mirrored into the ledger. DFTPS only reads it: it never places an order or moves funds."
        actions={syncing && <ExchangeActions status={data!} />}
      />
      {status.isPending ? (
        <Card>
          <LoadingBlock rows={4} />
        </Card>
      ) : !data ? (
        <Card>
          <ErrorState error={status.error} onRetry={() => void status.refetch()} />
        </Card>
      ) : !data.configured ? (
        <NotConfigured status={data} />
      ) : (
        <>
          <ExchangeBanners status={data} />
          <ExchangeKpis status={data} />
          <BalancesCard className="mt-4" />
          <ActivityCard className="mt-4" />
        </>
      )}
    </>
  );
}

function ExchangeActions({ status }: { status: ExchangeStatus }) {
  const sync = useExchangeSync();
  const rebaseline = useExchangeRebaseline();
  const error = sync.error ?? rebaseline.error;
  return (
    <>
      {error && <span className="text-xs text-critical-ink">{error instanceof ApiError ? error.message : "Request failed"}</span>}
      <Button
        variant="secondary"
        icon={RotateCcw}
        loading={rebaseline.isPending}
        title="Start new books from a fresh opening balance, e.g. after a testnet reset"
        onClick={() => {
          const message =
            "Re-baseline the Binance mirror?\n\nThe current connection is retired and a new opening balance is " +
            "taken at the next sync, into new ledger accounts. Old postings are kept. Use this after a " +
            `Binance ${status.environment === "testnet" ? "testnet reset" : "history change"} the mirror cannot follow.`;
          if (window.confirm(message)) rebaseline.mutate();
        }}
      >
        Rebaseline
      </Button>
      <Button variant="primary" icon={RefreshCw} loading={sync.isPending || status.sync?.running} onClick={() => sync.mutate()}>
        Sync now
      </Button>
    </>
  );
}

function NotConfigured({ status }: { status: ExchangeStatus }) {
  const title = status.config_error
    ? "Binance settings not understood"
    : status.environment === "off"
      ? "Binance is off"
      : "No Binance key configured";
  return (
    <Card>
      <EmptyState icon={KeyRound} title={title}>
        {status.config_error ? (
          <p className="mx-auto max-w-xl text-serious">{status.config_error}</p>
        ) : (
          <p className="mx-auto max-w-xl">{status.guidance}</p>
        )}
        <ol className="mx-auto mt-3 max-w-xl list-decimal space-y-1 pl-5 text-left">
          <li>
            In <span className="font-mono">.env</span>: <span className="font-mono">BINANCE_ENVIRONMENT=testnet</span>, then{" "}
            <span className="font-mono">make up</span>.
          </li>
          <li>
            <span className="font-mono">make binance-key</span>: the signer makes an Ed25519 key, seals it with your passphrase and
            shows its public key.
          </li>
          <li>
            On <span className="font-mono">testnet.binance.vision</span>: Register Public Key (play money), with only reading
            allowed; paste the API key Binance shows back into the command.
          </li>
          <li>
            After each start of DFTPS: <span className="font-mono">make binance-unlock</span>. Or try it all offline first:{" "}
            <span className="font-mono">make up-fake-binance</span>.
          </li>
        </ol>
      </EmptyState>
    </Card>
  );
}

function ExchangeBanners({ status }: { status: ExchangeStatus }) {
  const connection = status.connection;
  const run = status.reconciliation;
  return (
    <div className="mb-4 space-y-3">
      {status.notice && (
        <Banner tone="warn" icon={TriangleExclamationPoint} title="Live Binance account · read-only key enforced">
          {status.notice}
        </Banner>
      )}
      {status.environment === "testnet" && (
        <Banner tone="accent" icon={FlaskConical} title={`Binance Spot Testnet · ${status.rest_url}`}>
          Play money. The testnet is reset from time to time: when the mirror no longer matches afterwards, use{" "}
          <span className="font-medium">Rebaseline</span>.
        </Banner>
      )}
      {status.key?.locked && (
        <Banner tone="warn" icon={Lock} title="The Binance key is locked: nothing is synced">
          It is after every start of DFTPS. On this computer, in the DFTPS folder: <span className="font-mono">make binance-unlock</span>
        </Banner>
      )}
      {status.key?.source === "env" && (
        <Banner tone="warn" icon={KeyRound} title="The Binance secret is in .env">
          Move it into the signer (<Link to="/security" className="text-link hover:underline">Security</Link>): make binance-key,
          then delete BINANCE_API_SECRET from .env.
        </Banner>
      )}
      {connection?.status === "BLOCKED" && (
        <Banner tone="critical" icon={ShieldCheck} title="Key refused: nothing is synced">
          {connection.status_detail}
        </Banner>
      )}
      {connection?.status === "ERROR" && (
        <Banner tone="critical" icon={TriangleExclamationPoint} title="The last sync failed">
          {status.sync?.last?.detail || connection.status_detail}
        </Banner>
      )}
      {run?.status === "MISMATCH" && (
        <Banner tone="critical" icon={Scale} title={`Ledger and Binance disagree on ${run.mismatched_assets.join(", ")}`}>
          Something changed the balance that DFTPS does not mirror (Earn, Convert, dust, a pair outside{" "}
          {status.symbols.join(", ")}), or the testnet was reset. It is reported, never absorbed by an adjustment.
        </Banner>
      )}
      {status.unknown_symbols.length > 0 && (
        <Banner tone="warn" icon={TriangleExclamationPoint} title="Pairs not listed on this Binance environment">
          {status.unknown_symbols.join(", ")}: trades on them are not mirrored.
        </Banner>
      )}
    </div>
  );
}

function ExchangeKpis({ status }: { status: ExchangeStatus }) {
  const run = status.reconciliation;
  const connection = status.connection;
  const last = status.sync?.last;
  const stream = status.user_stream;
  return (
    <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
      <StatTile
        label="Reconciliation"
        icon={Scale}
        value={run ? <StatusDot status={run.status} /> : <span className="text-ink-3">Not yet</span>}
        context={
          run
            ? `${formatNumber(run.assets_checked)} assets · checked ${formatRelative(run.last_checked_at)} · ${formatNumber(run.checks)}×`
            : "after the opening balance is posted"
        }
      />
      <StatTile
        label={`Connection · Binance ${status.environment}`}
        icon={KeyRound}
        value={connection ? <StatusDot status={connection.status} /> : <span className="text-ink-3">Connecting</span>}
        context={
          connection
            ? `${status.key?.key_type === "ed25519" ? "Ed25519 " : ""}key ${connection.key_fingerprint} · opening ${humanize(connection.opening_status).toLowerCase()}`
            : status.guidance
        }
      />
      <StatTile
        label="Last sync"
        icon={RefreshCw}
        value={last ? <StatusDot status={last.outcome} /> : <span className="text-ink-3">—</span>}
        context={
          last
            ? `${formatRelative(last.finished_at)} · ${triggerLabel(last.trigger)} · weight ${status.sync?.used_weight_1m ?? "—"}/6000`
            : "waiting for the first sync"
        }
      />
      <StatTile
        label="User data stream"
        icon={Radio}
        value={stream ? <StatusDot status={stream.state} /> : <span className="text-ink-3">Disabled</span>}
        context={
          stream
            ? stream.last_error && stream.state !== "SUBSCRIBED"
              ? stream.last_error
              : `${formatNumber(stream.events_received)} events${stream.last_event_type ? ` · last ${stream.last_event_type}` : ""}`
            : `polling every ${status.sync?.interval_seconds ?? "—"} s`
        }
      />
    </div>
  );
}

/** "user-stream:executionReport" -> "doorbell: executionReport" */
function triggerLabel(trigger: string): string {
  if (trigger.startsWith("user-stream:")) return `doorbell: ${trigger.slice("user-stream:".length)}`;
  return trigger;
}

function BalancesCard({ className }: { className?: string }) {
  const balances = useExchangeBalances();
  const status = useExchangeStatus();
  const lines = status.data?.reconciliation?.lines ?? [];
  // Assets the ledger still holds but Binance no longer reports (sold to zero, withdrawn).
  const held = new Set((balances.data ?? []).map((b) => b.asset));
  const ledgerOnly = lines.filter((line) => !held.has(line.asset) && (line.ledger !== 0 || line.difference !== 0));
  return (
    <Card
      className={className}
      title="Balances"
      subtitle={
        <>
          What Binance reports, and what the ledger's mirrored wallet accounts hold.{" "}
          <span className="text-ink-3">expected = ledger + queued − withdrawals in flight.</span>
        </>
      }
      bodyClassName="p-0"
    >
      {balances.isPending ? (
        <LoadingBlock rows={4} />
      ) : !balances.data ? (
        <ErrorState error={balances.error} onRetry={() => void balances.refetch()} />
      ) : (
        <DataTable
          caption="Exchange balances"
          stale={balances.isPlaceholderData}
          rows={[...balances.data.map((b) => ({ asset: b.asset, balance: b, line: b.reconciliation })), ...ledgerOnly.map((line) => ({ asset: line.asset, balance: null, line }))]}
          rowKey={(r) => r.asset}
          empty={<EmptyState icon={Coins} title="The Binance account holds nothing yet" />}
          columns={[
            { key: "asset", header: "Asset", cell: (r) => <span className="font-semibold text-ink">{r.asset}</span> },
            { key: "binance", header: "Binance", align: "right", cell: (r) => <BinanceAmount balance={r.balance} /> },
            { key: "ledger", header: "Ledger", align: "right", cell: (r) => (r.line ? <Minor amount={r.line.ledger} asset={r.asset} /> : "—") },
            {
              key: "pending",
              header: "Queued · in flight",
              align: "right",
              hideBelow: "lg",
              cell: (r) => <PendingAmounts line={r.line} asset={r.asset} />,
            },
            {
              key: "difference",
              header: "Difference",
              align: "right",
              cell: (r) =>
                r.line ? (
                  <Minor
                    amount={r.line.difference}
                    asset={r.asset}
                    className={r.line.difference === 0 ? "text-ink-3" : "font-semibold text-critical-ink"}
                    sign
                  />
                ) : (
                  "—"
                ),
            },
            { key: "status", header: "Status", cell: (r) => (r.line ? <StatusBadge status={r.line.status} /> : <StatusBadge status="CHECKING" label="Not checked yet" />) },
            {
              key: "account",
              header: "Ledger account",
              hideBelow: "xl",
              cell: (r) => (r.balance ? <IdChip id={r.balance.ledger_account_id} /> : null),
            },
          ]}
        />
      )}
    </Card>
  );
}

function BinanceAmount({ balance }: { balance: ExchangeBalance | null }) {
  if (!balance) return <span className="num text-ink-3">0</span>;
  return (
    <span className="inline-flex flex-col items-end">
      {/* Same units and decimals as the ledger column; a total too precise for the ledger shows as reported. */}
      {balance.total_minor !== null ? <Minor amount={balance.total_minor} asset={balance.asset} /> : <Qty value={balance.total} />}
      {balance.locked !== "0" && <span className="text-[11px] text-ink-3">{formatQuantity(balance.locked)} in open orders</span>}
    </span>
  );
}

function Minor({ amount, asset, className, sign = false }: { amount: number; asset: string; className?: string; sign?: boolean }) {
  return <span className={clsx("num whitespace-nowrap", className)}>{formatMinor(amount, asset, { sign: sign ? "always" : "auto" })}</span>;
}

function PendingAmounts({ line, asset }: { line: AssetLine | null; asset: string }) {
  if (!line || (line.queued === 0 && line.in_flight === 0)) return <span className="text-ink-3">—</span>;
  return (
    <span className="inline-flex flex-col items-end text-xs">
      {line.queued !== 0 && (
        <span>
          <Minor amount={line.queued} asset={asset} sign /> <span className="text-ink-3">queued</span>
        </span>
      )}
      {line.in_flight !== 0 && (
        <span>
          <Minor amount={-line.in_flight} asset={asset} sign /> <span className="text-ink-3">in flight</span>
        </span>
      )}
    </span>
  );
}

function ActivityCard({ className }: { className?: string }) {
  // Changing the view also drops the offset (useUrlState does it in the same
  // navigation): each view starts at page one.
  const [view, setView] = useUrlState<"trades" | "deposits" | "withdrawals" | "syncs" | "reconciliation">("view", "trades");
  const [offsetText, setOffset] = useUrlState<string>("offset", "0");
  const offset = Number(offsetText) || 0;
  return (
    <Card
      className={className}
      title="Activity"
      subtitle="Every record read from Binance and where it stands with the ledger"
      bodyClassName="p-0"
      actions={
        <Segmented
          size="sm"
          label="Activity view"
          value={view}
          onChange={setView}
          options={[
            { value: "trades", label: "Trades" },
            { value: "deposits", label: "Deposits" },
            { value: "withdrawals", label: "Withdrawals" },
            { value: "reconciliation", label: "Reconciliation" },
            { value: "syncs", label: "Sync runs" },
          ]}
        />
      }
    >
      {view === "trades" && <TradesTable offset={offset} onPage={(next) => setOffset(String(next))} />}
      {view === "deposits" && <DepositsTable offset={offset} onPage={(next) => setOffset(String(next))} />}
      {view === "withdrawals" && <WithdrawalsTable offset={offset} onPage={(next) => setOffset(String(next))} />}
      {view === "reconciliation" && <ReconciliationTable offset={offset} onPage={(next) => setOffset(String(next))} />}
      {view === "syncs" && <SyncRunsTable offset={offset} onPage={(next) => setOffset(String(next))} />}
    </Card>
  );
}

interface TableProps {
  offset: number;
  onPage: (offset: number) => void;
}

function LedgerCell({ status, detail, reference }: { status: string; detail: string | null; reference: string | null }) {
  return (
    <span className="inline-flex items-center gap-2" title={detail ?? reference ?? undefined}>
      <StatusBadge status={status} />
      {status === "POSTED" && (
        <Link to="/ledger?type=EXCHANGE" className="text-[11px] text-link hover:underline" onClick={(e) => e.stopPropagation()}>
          journal
        </Link>
      )}
    </span>
  );
}

function TradesTable({ offset, onPage }: TableProps) {
  const trades = useExchangeTrades({ limit: PAGE, offset });
  if (trades.isPending) return <LoadingBlock rows={6} />;
  if (!trades.data) return <ErrorState error={trades.error} onRetry={() => void trades.refetch()} />;
  return (
    <>
      <DataTable
        dense
        caption="Trades"
        stale={trades.isPlaceholderData}
        rows={trades.data.items}
        rowKey={(t) => String(t.id)}
        empty={<EmptyState icon={History} title="No trades since the opening balance" />}
        columns={[
          { key: "time", header: "Executed", cell: (t) => <span className="num text-xs text-ink-2">{formatDayTime(t.executed_at)}</span> },
          {
            key: "pair",
            header: "Pair",
            cell: (t) => (
              <span className="inline-flex items-center gap-2">
                <span className={clsx("text-[11px] font-semibold", t.side === "BUY" ? "text-good-ink" : "text-critical-ink")}>{t.side}</span>
                <span className="font-medium">{t.symbol}</span>
              </span>
            ),
          },
          { key: "qty", header: "Quantity", align: "right", cell: (t) => <Qty value={t.qty} asset={t.base_asset} /> },
          { key: "price", header: "Price", align: "right", hideBelow: "md", cell: (t) => <Qty value={t.price} asset={t.quote_asset} /> },
          { key: "quote", header: "Total", align: "right", hideBelow: "lg", cell: (t) => <Qty value={t.quote_qty} asset={t.quote_asset} /> },
          {
            key: "fee",
            header: "Fee",
            align: "right",
            hideBelow: "xl",
            cell: (t) => (t.commission === "0" ? <span className="text-ink-3">—</span> : <Qty value={t.commission} asset={t.commission_asset} />),
          },
          { key: "id", header: "Trade", hideBelow: "2xl", cell: (t) => <span className="font-mono text-[12px] text-ink-2">#{t.trade_id}</span> },
          { key: "ledger", header: "Ledger", cell: (t) => <LedgerCell status={t.ledger_status} detail={t.ledger_detail} reference={t.reference} /> },
        ]}
      />
      <Pagination offset={offset} limit={PAGE} count={trades.data.items.length} total={trades.data.total} onChange={onPage} />
    </>
  );
}

function WalletNote() {
  return (
    <p className="border-t border-line px-4 py-2.5 text-[11px] text-ink-3">
      Deposits and withdrawals are read from Binance's wallet history, which only the live API has: the Spot Testnet
      has no wallet endpoints.
    </p>
  );
}

function DepositsTable({ offset, onPage }: TableProps) {
  const deposits = useExchangeDeposits({ limit: PAGE, offset });
  if (deposits.isPending) return <LoadingBlock rows={6} />;
  if (!deposits.data) return <ErrorState error={deposits.error} onRetry={() => void deposits.refetch()} />;
  return (
    <>
      <DataTable
        dense
        caption="Deposits"
        stale={deposits.isPlaceholderData}
        rows={deposits.data.items}
        rowKey={(d) => String(d.id)}
        empty={<EmptyState icon={ArrowDownToLine} title="No deposits" />}
        columns={[
          { key: "time", header: "Received", cell: (d) => <span className="num text-xs text-ink-2">{formatDayTime(d.inserted_at)}</span> },
          { key: "amount", header: "Amount", align: "right", cell: (d) => <Qty value={d.amount} asset={d.coin} /> },
          { key: "network", header: "Network", hideBelow: "md", cell: (d) => <span className="text-ink-2">{d.network}</span> },
          { key: "status", header: "Binance status", cell: (d) => <StatusBadge status={d.status} /> },
          { key: "tx", header: "Transaction", hideBelow: "xl", cell: (d) => <span className="font-mono text-[12px] text-ink-3">{shortId(d.tx_id || null)}</span> },
          { key: "ledger", header: "Ledger", cell: (d) => <LedgerCell status={d.ledger_status} detail={d.ledger_detail} reference={d.reference} /> },
        ]}
      />
      <Pagination offset={offset} limit={PAGE} count={deposits.data.items.length} total={deposits.data.total} onChange={onPage} />
      <WalletNote />
    </>
  );
}

function WithdrawalsTable({ offset, onPage }: TableProps) {
  const withdrawals = useExchangeWithdrawals({ limit: PAGE, offset });
  if (withdrawals.isPending) return <LoadingBlock rows={6} />;
  if (!withdrawals.data) return <ErrorState error={withdrawals.error} onRetry={() => void withdrawals.refetch()} />;
  return (
    <>
      <DataTable
        dense
        caption="Withdrawals"
        stale={withdrawals.isPlaceholderData}
        rows={withdrawals.data.items}
        rowKey={(w) => String(w.id)}
        empty={<EmptyState icon={ArrowUpFromLine} title="No withdrawals" />}
        columns={[
          { key: "time", header: "Applied", cell: (w) => <span className="num text-xs text-ink-2">{formatDayTime(w.applied_at)}</span> },
          { key: "amount", header: "Amount", align: "right", cell: (w) => <Qty value={w.amount} asset={w.coin} /> },
          { key: "fee", header: "Fee", align: "right", hideBelow: "md", cell: (w) => <Qty value={w.fee} asset={w.coin} /> },
          { key: "status", header: "Binance status", cell: (w) => <StatusBadge status={w.status} /> },
          { key: "id", header: "ID", hideBelow: "xl", cell: (w) => <span className="font-mono text-[12px] text-ink-3">{w.external_id}</span> },
          { key: "ledger", header: "Ledger", cell: (w) => <LedgerCell status={w.ledger_status} detail={w.ledger_detail} reference={w.reference} /> },
        ]}
      />
      <Pagination offset={offset} limit={PAGE} count={withdrawals.data.items.length} total={withdrawals.data.total} onChange={onPage} />
      <WalletNote />
    </>
  );
}

function ReconciliationTable({ offset, onPage }: TableProps) {
  const runs = useExchangeReconciliation({ limit: PAGE, offset });
  if (runs.isPending) return <LoadingBlock rows={6} />;
  if (!runs.data) return <ErrorState error={runs.error} onRetry={() => void runs.refetch()} />;
  return (
    <>
      <DataTable
        dense
        caption="Reconciliation history"
        stale={runs.isPlaceholderData}
        rows={runs.data.items}
        rowKey={(r) => String(r.id)}
        empty={<EmptyState icon={Scale} title="Not reconciled yet" />}
        columns={[
          { key: "time", header: "Since", cell: (r) => <span className="num text-xs text-ink-2">{formatDayTime(r.created_at)}</span> },
          { key: "status", header: "Result", cell: (r) => <StatusBadge status={r.status} /> },
          { key: "assets", header: "Assets", align: "right", cell: (r) => formatNumber(r.assets_checked) },
          {
            key: "mismatched",
            header: "Different",
            cell: (r) => (r.mismatched_assets.length ? <span className="font-medium text-critical-ink">{r.mismatched_assets.join(", ")}</span> : <span className="text-ink-3">—</span>),
          },
          { key: "checks", header: "Checks", align: "right", hideBelow: "md", cell: (r) => formatNumber(r.checks) },
          { key: "last", header: "Last checked", hideBelow: "lg", cell: (r) => <span className="text-xs text-ink-2">{formatRelative(r.last_checked_at)}</span> },
        ]}
      />
      <Pagination offset={offset} limit={PAGE} count={runs.data.items.length} total={runs.data.total} onChange={onPage} />
      <p className="border-t border-line px-4 py-2.5 text-[11px] text-ink-3">
        A new row is stored only when the result changes; repeats count as checks. A first difference is CHECKING; it
        becomes a MISMATCH only when newer evidence from Binance confirms it (a newer snapshot, and on live, newer
        wallet history).
      </p>
    </>
  );
}

function SyncRunsTable({ offset, onPage }: TableProps) {
  const runs = useExchangeSyncRuns({ limit: PAGE, offset });
  if (runs.isPending) return <LoadingBlock rows={6} />;
  if (!runs.data) return <ErrorState error={runs.error} onRetry={() => void runs.refetch()} />;
  return (
    <>
      <DataTable
        dense
        caption="Sync runs"
        stale={runs.isPlaceholderData}
        rows={runs.data.items}
        rowKey={(r) => String(r.id)}
        empty={<EmptyState icon={RefreshCw} title="No sync has run" />}
        columns={[
          { key: "time", header: "Started", cell: (r) => <span className="num text-xs text-ink-2">{formatDayTime(r.started_at)}</span> },
          { key: "trigger", header: "Trigger", cell: (r) => <span className="font-mono text-[12px] text-ink-2">{triggerLabel(r.trigger)}</span> },
          { key: "outcome", header: "Outcome", cell: (r) => <StatusBadge status={r.outcome} /> },
          {
            key: "new",
            header: "New records",
            align: "right",
            hideBelow: "md",
            cell: (r) => `${r.new_trades} · ${r.new_deposits} · ${r.new_withdrawals}`,
          },
          { key: "events", header: "To ledger", align: "right", hideBelow: "lg", cell: (r) => formatNumber(r.events_queued) },
          {
            key: "took",
            header: "Took",
            align: "right",
            hideBelow: "xl",
            cell: (r) => `${Math.max(0, new Date(r.finished_at).getTime() - new Date(r.started_at).getTime())} ms`,
          },
          { key: "detail", header: "Detail", hideBelow: "lg", cell: (r) => <span className="text-xs text-ink-3">{r.detail || "—"}</span> },
        ]}
      />
      <Pagination offset={offset} limit={PAGE} count={runs.data.items.length} total={runs.data.total} onChange={onPage} />
    </>
  );
}
