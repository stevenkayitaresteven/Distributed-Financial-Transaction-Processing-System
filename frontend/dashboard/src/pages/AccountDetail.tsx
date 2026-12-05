import { ArrowDownToLine, ArrowLeft, ArrowRight, Pause, Play, Send } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { AccountRef, KindBadge, Money, RiskScore } from "@/components/domain";
import { StatusBadge, StatusDot } from "@/components/ui/Badge";
import { Card } from "@/components/ui/Card";
import { Button, IdChip, Pagination } from "@/components/ui/controls";
import { DataTable } from "@/components/ui/DataTable";
import { EmptyState, ErrorState, LoadingBlock } from "@/components/ui/feedback";
import { StatTile } from "@/components/ui/StatTile";
import { ApiError } from "@/lib/api";
import { formatDateTime, formatMoney, formatNumber, formatRelative, humanize } from "@/lib/format";
import { useTitle } from "@/lib/hooks";
import {
  useAccount,
  useBalance,
  useNotifications,
  usePayments,
  useRiskAssessments,
  useSetAccountStatus,
  useStatement,
} from "@/lib/queries";
import type { Account } from "@/lib/types";

export function AccountDetailPage() {
  const { accountId = "" } = useParams();
  const account = useAccount(accountId);
  useTitle(account.data?.owner_name ?? "Account");

  if (account.isPending) return <LoadingBlock rows={8} />;
  if (!account.data) {
    const notFound = account.error instanceof ApiError && (account.error.status === 404 || account.error.status === 422);
    return (
      <Card>
        {notFound ? (
          <EmptyState title="No account with this ID" action={<Link to="/accounts" className="text-xs text-link">Back to accounts</Link>}>
            <span className="font-mono">{accountId}</span>
          </EmptyState>
        ) : (
          <ErrorState error={account.error} onRetry={() => void account.refetch()} />
        )}
      </Card>
    );
  }
  return <AccountView account={account.data} />;
}

function AccountView({ account }: { account: Account }) {
  const balance = useBalance(account.id);
  const setStatus = useSetAccountStatus();
  const payments = usePayments({ account_id: account.id, limit: 200 });
  const counts = payments.data?.items.reduce(
    (acc, p) => ({ ...acc, [p.status]: (acc[p.status] ?? 0) + 1 }),
    {} as Record<string, number>,
  );

  return (
    <>
      <Link to="/accounts" className="mb-3 inline-flex items-center gap-1 text-xs text-ink-2 hover:text-ink">
        <ArrowLeft className="size-3.5" /> Accounts
      </Link>
      <div className="mb-5 flex flex-wrap items-end justify-between gap-4">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <h1 className="truncate text-xl font-semibold tracking-tight text-ink">{account.owner_name}</h1>
            <StatusBadge status={account.status} />
          </div>
          <div className="mt-1 flex items-center gap-2 text-xs text-ink-3">
            <IdChip id={account.id} full /> · {account.currency} · opened {formatDateTime(account.created_at)}
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          {account.status === "ACTIVE" && (
            <Button
              variant="danger"
              icon={Pause}
              loading={setStatus.isPending}
              onClick={() => {
                if (window.confirm(`Freeze ${account.owner_name}? Debits will be declined until it is unfrozen.`)) {
                  setStatus.mutate({ id: account.id, status: "FROZEN" });
                }
              }}
            >
              Freeze
            </Button>
          )}
          {account.status === "FROZEN" && (
            <Button icon={Play} loading={setStatus.isPending} onClick={() => setStatus.mutate({ id: account.id, status: "ACTIVE" })}>
              Unfreeze
            </Button>
          )}
          <Link
            to={`/payments?kind=DEPOSIT&to=${account.id}`}
            className="inline-flex h-9 items-center gap-1.5 rounded-md border border-line-strong bg-raised px-3.5 text-[13px] font-medium text-ink hover:bg-hover"
          >
            <ArrowDownToLine className="size-4" /> Deposit
          </Link>
          <Link
            to={`/payments?from=${account.id}`}
            className="inline-flex h-9 items-center gap-1.5 rounded-md bg-accent-strong px-3.5 text-[13px] font-medium text-white hover:bg-accent-hover"
          >
            <Send className="size-4" /> Send transfer
          </Link>
        </div>
      </div>
      {setStatus.error && <p role="alert" className="mb-3 text-xs text-critical-ink">{setStatus.error.message}</p>}

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatTile
          hero
          className="sm:col-span-2"
          label="Ledger balance"
          loading={balance.isPending}
          value={formatMoney(balance.data?.balance ?? 0, account.currency)}
          context={balance.data?.as_of ? `as of ${formatDateTime(balance.data.as_of)}` : "no postings yet"}
        />
        <StatTile
          label="Payments"
          loading={payments.isPending}
          value={formatNumber(payments.data?.items.length ?? 0)}
          context={`${counts?.COMPLETED ?? 0} completed · ${counts?.DECLINED ?? 0} declined${(payments.data?.items.length ?? 0) >= 200 ? " (latest 200)" : ""}`}
        />
        <StatTile
          label="Last activity"
          loading={payments.isPending}
          value={payments.data?.items[0] ? formatRelative(payments.data.items[0].created_at) : "—"}
          context={payments.data?.items[0] ? formatDateTime(payments.data.items[0].created_at) : "never used"}
        />
      </div>

      <div className="mt-4 grid grid-cols-1 gap-4 xl:grid-cols-12">
        <StatementCard account={account} className="xl:col-span-8" />
        <div className="flex flex-col gap-4 xl:col-span-4">
          <RiskCard accountId={account.id} />
          <NotificationsCard accountId={account.id} />
        </div>
        <PaymentsCard account={account} className="xl:col-span-12" />
      </div>
    </>
  );
}

const STATEMENT_PAGE = 20;

function StatementCard({ account, className }: { account: Account; className?: string }) {
  const [offset, setOffset] = useState(0);
  const statement = useStatement(account.id, { limit: STATEMENT_PAGE, offset });
  const navigate = useNavigate();
  return (
    <Card className={className} title="Statement" subtitle="Ledger postings on this account, newest first" bodyClassName="p-0">
      {statement.isPending ? (
        <LoadingBlock rows={8} />
      ) : !statement.data ? (
        <ErrorState error={statement.error} onRetry={() => void statement.refetch()} />
      ) : (
        <>
          <DataTable
            dense
            caption="Statement"
            stale={statement.isPlaceholderData}
            rows={statement.data.items}
            rowKey={(line) => String(line.id)}
            onRowClick={(line) => line.payment_id && navigate(`/payments/${line.payment_id}`)}
            empty={<EmptyState title="No postings yet">A deposit or transfer creates the first ones.</EmptyState>}
            columns={[
              { key: "time", header: "Time", cell: (l) => <span className="num text-xs text-ink-2">{formatDateTime(l.created_at)}</span> },
              { key: "kind", header: "Type", cell: (l) => <KindBadge kind={l.kind} />, hideBelow: "md" },
              {
                key: "payment",
                header: "Payment",
                cell: (l) =>
                  l.payment_id ? <IdChip id={l.payment_id} to={`/payments/${l.payment_id}`} /> : <span className="text-xs text-ink-3">{l.description}</span>,
              },
              {
                key: "debit",
                header: "Debit",
                align: "right",
                cell: (l) => (l.direction === "DEBIT" ? <Money amount={-l.amount} currency={statement.data!.currency} /> : null),
              },
              {
                key: "credit",
                header: "Credit",
                align: "right",
                cell: (l) =>
                  l.direction === "CREDIT" ? (
                    <Money amount={l.amount} currency={statement.data!.currency} sign="always" className="text-good-ink" />
                  ) : null,
              },
              {
                key: "after",
                header: "Balance",
                align: "right",
                cell: (l) => <Money amount={l.balance_after} currency={statement.data!.currency} className="text-ink-2" />,
              },
            ]}
          />
          <Pagination offset={offset} limit={STATEMENT_PAGE} count={statement.data.items.length} onChange={setOffset} />
        </>
      )}
    </Card>
  );
}

function PaymentsCard({ account, className }: { account: Account; className?: string }) {
  const payments = usePayments({ account_id: account.id, limit: 10 });
  const navigate = useNavigate();
  return (
    <Card className={className} title="Recent payments" subtitle="Sent and received" bodyClassName="p-0">
      {payments.isPending ? (
        <LoadingBlock rows={5} />
      ) : !payments.data ? (
        <ErrorState error={payments.error} onRetry={() => void payments.refetch()} />
      ) : (
        <DataTable
          dense
          caption="Recent payments"
          rows={payments.data.items}
          rowKey={(p) => p.id}
          onRowClick={(p) => navigate(`/payments/${p.id}`)}
          empty={<EmptyState title="No payments yet" />}
          columns={[
            { key: "id", header: "Payment", cell: (p) => <IdChip id={p.id} to={`/payments/${p.id}`} /> },
            {
              key: "direction",
              header: "Counterparty",
              cell: (p) =>
                p.destination_account_id === account.id ? (
                  <span className="flex items-center gap-1.5">
                    <span className="text-xs text-ink-3">from</span> <AccountRef id={p.source_account_id} />
                  </span>
                ) : (
                  <span className="flex items-center gap-1.5">
                    <span className="text-xs text-ink-3">to</span> <AccountRef id={p.destination_account_id} />
                  </span>
                ),
            },
            {
              key: "amount",
              header: "Amount",
              align: "right",
              cell: (p) => (
                <Money
                  amount={p.destination_account_id === account.id ? p.amount : -p.amount}
                  currency={p.currency}
                  sign="always"
                  className={p.status === "DECLINED" ? "text-ink-3 line-through" : undefined}
                />
              ),
            },
            {
              key: "status",
              header: "Status",
              cell: (p) => (
                <span className="flex items-center gap-2">
                  <StatusBadge status={p.status} />
                  {p.decline_reason && <span className="text-[11px] text-ink-3">{humanize(p.decline_reason)}</span>}
                </span>
              ),
            },
            { key: "time", header: "Created", hideBelow: "md", cell: (p) => <span className="num text-xs text-ink-2">{formatDateTime(p.created_at)}</span> },
          ]}
        />
      )}
    </Card>
  );
}

function RiskCard({ accountId }: { accountId: string }) {
  const risk = useRiskAssessments({ account_id: accountId, limit: 5 });
  const navigate = useNavigate();
  return (
    <Card
      title="Risk"
      subtitle="Latest scores where this account paid"
      bodyClassName="p-0"
      actions={<Link to="/risk" className="text-xs text-link hover:underline">Risk Engine</Link>}
    >
      {risk.isPending ? (
        <LoadingBlock rows={3} />
      ) : !risk.data?.items.length ? (
        <EmptyState title="No assessments" className="py-6" />
      ) : (
        <ul className="divide-y divide-line/70">
          {risk.data.items.map((a) => (
            <li key={a.payment_id}>
              <button
                type="button"
                onClick={() => navigate(`/payments/${a.payment_id}`)}
                className="flex w-full items-center gap-3 px-4 py-2.5 text-left hover:bg-raised/70"
              >
                <StatusDot status={a.level} />
                <span className="min-w-0 flex-1 truncate text-xs text-ink-3">{a.rules.map((r) => r.code).join(", ") || "no rule hit"}</span>
                <RiskScore score={a.score} level={a.level} />
              </button>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

function NotificationsCard({ accountId }: { accountId: string }) {
  const notes = useNotifications({ account_id: accountId, limit: 6 });
  return (
    <Card title="Notifications" subtitle="What the customer was told" bodyClassName="p-0">
      {notes.isPending ? (
        <LoadingBlock rows={3} />
      ) : !notes.data?.items.length ? (
        <EmptyState title="None yet" className="py-6" />
      ) : (
        <ul className="divide-y divide-line/70">
          {notes.data.items.map((n) => (
            <li key={n.id} className="px-4 py-2.5">
              <p className="text-[13px] text-ink">{n.message}</p>
              <p className="mt-0.5 flex items-center gap-1 text-[11px] text-ink-3">
                {formatRelative(n.created_at)}
                <ArrowRight className="size-3" aria-hidden />
                <Link to={`/payments/${n.payment_id}`} className="text-link hover:underline">
                  payment
                </Link>
              </p>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

