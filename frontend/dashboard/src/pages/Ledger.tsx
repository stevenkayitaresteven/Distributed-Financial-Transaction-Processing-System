import { clsx } from "clsx";
import { BookOpen, Scale } from "lucide-react";
import { Fragment } from "react";
import { Link } from "react-router";

import { AccountRef, KindBadge, Money, ledgerAccountLabel } from "@/components/domain";
import { Badge, StatusBadge } from "@/components/ui/Badge";
import { Card, PageHeader } from "@/components/ui/Card";
import { IdChip, Pagination, Segmented } from "@/components/ui/controls";
import { DataTable } from "@/components/ui/DataTable";
import { EmptyState, ErrorState, LoadingBlock } from "@/components/ui/feedback";
import { formatDateTime, formatMinor, formatMoney, formatNumber, humanize } from "@/lib/format";
import { useTitle, useUrlState } from "@/lib/hooks";
import { useBalances, useLedgerSummary, useLedgerTransactions, useTrialBalance } from "@/lib/queries";
import type { LedgerAccountKind, LedgerTransaction, TransactionKind, TransactionStatus } from "@/lib/types";

const PAGE = 20;

/** Journal type filter: each option is one or more transaction kinds. */
const JOURNAL_KINDS: Record<string, TransactionKind[]> = {
  TRANSFER: ["TRANSFER"],
  DEPOSIT: ["DEPOSIT"],
  EXCHANGE: ["EXCHANGE_OPENING", "EXCHANGE_TRADE", "EXCHANGE_FEE", "EXCHANGE_DEPOSIT", "EXCHANGE_WITHDRAWAL"],
};

export function LedgerPage() {
  useTitle("Ledger");
  const [view, setView] = useUrlState<"journal" | "balances" | "summary">("view", "journal");
  return (
    <>
      <PageHeader
        icon={<BookOpen className="size-5" />}
        title="Ledger"
        description="The source of truth for money: append-only, double-entry postings. Balances are derived from them, never edited."
        actions={
          <Segmented
            label="Ledger view"
            value={view}
            onChange={setView}
            options={[
              { value: "journal", label: "Journal" },
              { value: "balances", label: "Balances" },
              { value: "summary", label: "Summary" },
            ]}
          />
        }
      />
      <TrialBalanceCard />
      <div className="mt-4">
        {view === "journal" && <JournalCard />}
        {view === "balances" && <BalancesCard />}
        {view === "summary" && <SummaryCard />}
      </div>
    </>
  );
}

function TrialBalanceCard() {
  const trial = useTrialBalance();
  const data = trial.data;
  return (
    <Card bodyClassName="p-0">
      {trial.isPending ? (
        <LoadingBlock rows={3} />
      ) : !data ? (
        <ErrorState error={trial.error} onRetry={() => void trial.refetch()} />
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-[minmax(0,22rem)_1fr]">
          <div className="flex items-center gap-4 border-b border-line p-5 lg:border-r lg:border-b-0">
            <div
              className={clsx(
                "grid size-14 shrink-0 place-items-center rounded-xl border",
                data.balanced ? "border-good/30 bg-good/10 text-good-ink" : "border-critical/35 bg-critical/12 text-critical-ink",
              )}
            >
              <Scale className="size-7" aria-hidden />
            </div>
            <div>
              <div className="label-caps">Trial balance</div>
              <div className="mt-1 text-xl font-semibold text-ink">Σ Debit {data.balanced ? "=" : "≠"} Σ Credit</div>
              <div className="mt-1.5 flex flex-wrap items-center gap-2">
                <StatusBadge status={data.balanced ? "ok" : "fail"} label={data.balanced ? "Balanced" : "Out of balance"} />
                <span className="text-xs text-ink-3">{formatNumber(data.accounts_checked)} accounts re-summed</span>
              </div>
            </div>
          </div>
          <div className="min-w-0">
            <DataTable
              dense
              caption="Totals per currency"
              rows={data.currencies}
              rowKey={(c) => c.currency}
              empty={<p className="p-5 text-xs text-ink-3">No postings yet.</p>}
              columns={[
                { key: "currency", header: "Currency", cell: (c) => <span className="font-medium">{c.currency}</span> },
                { key: "postings", header: "Postings", align: "right", cell: (c) => formatNumber(c.postings) },
                // Amounts without the unit: the currency column names it, and
                // eight-decimal crypto totals would not fit beside the summary.
                { key: "debits", header: "Σ Debit", align: "right", cell: (c) => formatMinor(c.total_debits, c.currency) },
                { key: "credits", header: "Σ Credit", align: "right", cell: (c) => formatMinor(c.total_credits, c.currency) },
                {
                  key: "diff",
                  header: "Difference",
                  align: "right",
                  cell: (c) => (
                    <span className={c.total_debits === c.total_credits ? "text-ink-3" : "text-critical-ink"}>
                      {formatMinor(c.total_debits - c.total_credits, c.currency)}
                    </span>
                  ),
                },
                { key: "status", header: "Status", cell: (c) => <StatusBadge status={c.balanced ? "ok" : "fail"} label={c.balanced ? "Balanced" : "Unbalanced"} /> },
              ]}
            />
            {data.mismatches.length > 0 && (
              <div className="border-t border-line p-4">
                <div className="label-caps mb-2 text-critical-ink">Balance mismatches</div>
                <ul className="space-y-1 text-xs">
                  {data.mismatches.map((m) => (
                    <li key={m.account_id} className="flex flex-wrap gap-2">
                      <AccountRef id={m.account_id} /> recorded {m.recorded_balance}, postings say {m.computed_balance}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        </div>
      )}
    </Card>
  );
}

function JournalCard() {
  const [status, setStatus] = useUrlState<TransactionStatus | "">("status", "");
  const [kind, setKind] = useUrlState<"TRANSFER" | "DEPOSIT" | "EXCHANGE" | "">("type", "");
  const [offsetText, setOffset] = useUrlState<string>("offset", "0");
  const offset = Number(offsetText) || 0;
  const journal = useLedgerTransactions({ status: status || undefined, kind: JOURNAL_KINDS[kind], limit: PAGE, offset });

  return (
    <Card
      title="Journal"
      subtitle="Each transaction with its postings. A rejected transaction writes no postings."
      bodyClassName="p-0"
      actions={
        <>
          <Segmented
            size="sm"
            label="Type"
            value={kind}
            onChange={setKind}
            options={[
              { value: "", label: "All" },
              { value: "TRANSFER", label: "Transfers" },
              { value: "DEPOSIT", label: "Deposits" },
              { value: "EXCHANGE", label: "Exchange" },
            ]}
          />
          <Segmented
            size="sm"
            label="Status"
            value={status}
            onChange={setStatus}
            options={[
              { value: "", label: "Any" },
              { value: "POSTED", label: "Posted" },
              { value: "REJECTED", label: "Rejected" },
            ]}
          />
        </>
      }
    >
      {journal.isPending ? (
        <LoadingBlock rows={10} />
      ) : !journal.data ? (
        <ErrorState error={journal.error} onRetry={() => void journal.refetch()} />
      ) : !journal.data.items.length ? (
        <EmptyState icon={BookOpen} title="No transactions match" />
      ) : (
        <>
          <div className={clsx("relative overflow-x-auto transition-opacity", journal.isPlaceholderData && "opacity-60")}>
            <table className="w-full text-[13px]">
              <caption className="sr-only">Ledger journal</caption>
              <thead>
                <tr className="border-b border-line text-[11px] font-semibold tracking-wide whitespace-nowrap text-ink-3 uppercase">
                  <th scope="col" className="px-4 py-2.5 text-left">Transaction · Account</th>
                  <th scope="col" className="px-4 py-2.5 text-right">Debit</th>
                  <th scope="col" className="px-4 py-2.5 text-right">Credit</th>
                  <th scope="col" className="hidden px-4 py-2.5 text-right md:table-cell">Balance after</th>
                </tr>
              </thead>
              <tbody>
                {journal.data.items.map((txn) => (
                  <JournalEntry key={txn.id} txn={txn} />
                ))}
              </tbody>
            </table>
          </div>
          <Pagination
            offset={offset}
            limit={PAGE}
            count={journal.data.items.length}
            total={journal.data.total}
            onChange={(next) => setOffset(String(next))}
          />
        </>
      )}
    </Card>
  );
}

function JournalEntry({ txn }: { txn: LedgerTransaction }) {
  return (
    <Fragment>
      <tr className="border-t border-line-strong/70 bg-raised/40 first:border-t-0">
        <td colSpan={4} className="px-4 py-2">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <span className="num text-xs text-ink-2">{formatDateTime(txn.created_at)}</span>
            <IdChip id={txn.id} />
            <KindBadge kind={txn.kind} />
            <StatusBadge status={txn.status} />
            <span className="text-[13px] font-medium text-ink">
              <Money amount={txn.amount} currency={txn.currency} />
            </span>
            {txn.payment_id ? (
              <span className="text-xs text-ink-3">
                payment <IdChip id={txn.payment_id} to={`/payments/${txn.payment_id}`} />
              </span>
            ) : (
              <span className="min-w-0 truncate text-xs text-ink-3" title={txn.reference ?? undefined}>
                {txn.description}
                {txn.occurred_at && <> · at the exchange {formatDateTime(txn.occurred_at)}</>}
              </span>
            )}
          </div>
          {txn.status === "REJECTED" && (
            <div className="mt-1 text-xs text-critical-ink">
              {humanize(txn.reject_reason)}
              {txn.reject_detail && <span className="text-ink-3"> · {txn.reject_detail}</span>}
            </div>
          )}
        </td>
      </tr>
      {txn.postings.map((p) => (
        <tr key={p.id} className="border-t border-line/50">
          <td className={clsx("py-1.5 pr-4", p.direction === "CREDIT" ? "pl-10" : "pl-6")}>
            <AccountRef id={p.account_id} />
          </td>
          <td className="num px-4 py-1.5 text-right">{p.direction === "DEBIT" ? formatMoney(p.amount, txn.currency) : ""}</td>
          <td className="num px-4 py-1.5 text-right">{p.direction === "CREDIT" ? formatMoney(p.amount, txn.currency) : ""}</td>
          <td className="num hidden px-4 py-1.5 text-right text-ink-3 md:table-cell">{formatMoney(p.balance_after, txn.currency)}</td>
        </tr>
      ))}
    </Fragment>
  );
}

function BalancesCard() {
  const [kind, setKind] = useUrlState<LedgerAccountKind | "">("accounts", "CUSTOMER");
  const [offsetText, setOffset] = useUrlState<string>("offset", "0");
  const offset = Number(offsetText) || 0;
  const balances = useBalances({ kind: kind || undefined, limit: 50, offset });
  return (
    <Card
      title="Balances"
      subtitle="Current balance of every ledger account. System accounts (external funding, exchange contra accounts) run negative by design; exchange accounts mirror a Binance wallet."
      bodyClassName="p-0"
      actions={
        <Segmented
          size="sm"
          label="Account kind"
          value={kind}
          onChange={setKind}
          options={[
            { value: "CUSTOMER", label: "Customer" },
            { value: "SYSTEM", label: "System" },
            { value: "EXTERNAL", label: "Exchange" },
            { value: "", label: "All" },
          ]}
        />
      }
    >
      {balances.isPending ? (
        <LoadingBlock rows={10} />
      ) : !balances.data ? (
        <ErrorState error={balances.error} onRetry={() => void balances.refetch()} />
      ) : (
        <>
          <DataTable
            dense
            caption="Balances"
            stale={balances.isPlaceholderData}
            rows={balances.data.items}
            rowKey={(b) => b.account_id}
            empty={<EmptyState title="No ledger accounts" />}
            columns={[
              {
                key: "account",
                header: "Account",
                cell: (b) =>
                  b.kind === "CUSTOMER" ? (
                    <AccountRef id={b.account_id} />
                  ) : (
                    <span className="text-ink-2">
                      {ledgerAccountLabel(b)} · <IdChip id={b.account_id} />
                    </span>
                  ),
              },
              {
                key: "kind",
                header: "Kind",
                cell: (b) => <Badge tone={b.kind === "CUSTOMER" ? "neutral" : "accent"}>{b.kind === "EXTERNAL" ? "Exchange" : humanize(b.kind)}</Badge>,
              },
              { key: "currency", header: "Currency", cell: (b) => <span className="text-ink-2">{b.currency}</span> },
              { key: "balance", header: "Balance", align: "right", cell: (b) => <Money amount={b.balance} currency={b.currency} /> },
              { key: "asof", header: "Last posting", hideBelow: "md", cell: (b) => <span className="num text-xs text-ink-2">{formatDateTime(b.as_of)}</span> },
            ]}
          />
          <Pagination
            offset={offset}
            limit={50}
            count={balances.data.items.length}
            total={balances.data.total}
            onChange={(next) => setOffset(String(next))}
          />
        </>
      )}
    </Card>
  );
}

function SummaryCard() {
  const summary = useLedgerSummary();
  return (
    <Card
      title="Summary"
      subtitle={
        <>
          Transactions by currency, type and status. Compared with payments on the{" "}
          <Link to="/reports" className="text-link hover:underline">
            reconciliation report
          </Link>
          .
        </>
      }
      bodyClassName="p-0"
    >
      {summary.isPending ? (
        <LoadingBlock rows={5} />
      ) : !summary.data ? (
        <ErrorState error={summary.error} onRetry={() => void summary.refetch()} />
      ) : (
        <DataTable
          caption="Ledger summary"
          rows={summary.data.items}
          rowKey={(r) => `${r.currency}-${r.kind}-${r.status}`}
          empty={<EmptyState title="No transactions yet" />}
          columns={[
            { key: "currency", header: "Currency", cell: (r) => r.currency },
            { key: "kind", header: "Type", cell: (r) => <KindBadge kind={r.kind} /> },
            { key: "status", header: "Status", cell: (r) => <StatusBadge status={r.status} /> },
            { key: "count", header: "Transactions", align: "right", cell: (r) => formatNumber(r.transactions) },
            { key: "amount", header: "Amount", align: "right", cell: (r) => formatMoney(r.amount, r.currency) },
          ]}
        />
      )}
    </Card>
  );
}
