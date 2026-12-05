import { Plus, Search, Users } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import type { FormEvent } from "react";
import { useNavigate } from "react-router";

import { Money } from "@/components/domain";
import { StatusBadge } from "@/components/ui/Badge";
import { Card, PageHeader } from "@/components/ui/Card";
import { Button, Field, IdChip, Pagination, Segmented, Select } from "@/components/ui/controls";
import { DataTable } from "@/components/ui/DataTable";
import { Drawer } from "@/components/ui/Drawer";
import { EmptyState, ErrorState, LoadingBlock } from "@/components/ui/feedback";
import { StatTile } from "@/components/ui/StatTile";
import { CURRENCIES, formatDateTime, formatNumber } from "@/lib/format";
import { useTitle, useUrlState } from "@/lib/hooks";
import { useAccounts, useBalances, useCreateAccount } from "@/lib/queries";
import { useSettings } from "@/lib/settings";
import type { AccountStatus, Currency } from "@/lib/types";

const PAGE = 25;

export function AccountsPage() {
  useTitle("Accounts");
  const navigate = useNavigate();
  const [q, setQ] = useUrlState<string>("q", "");
  const [status, setStatus] = useUrlState<AccountStatus | "">("status", "");
  const [currency, setCurrency] = useUrlState<Currency | "">("currency", "");
  const [offsetText, setOffset] = useUrlState<string>("offset", "0");
  const offset = Number(offsetText) || 0;
  const [opening, setOpening] = useState(false);

  // Type freely; search once typing pauses.
  const [term, setTerm] = useState(q);
  useEffect(() => setTerm(q), [q]);
  useEffect(() => {
    if (term === q) return;
    const timer = setTimeout(() => setQ(term.trim()), 300);
    return () => clearTimeout(timer);
  }, [term, q, setQ]);

  const accounts = useAccounts({
    q: q || undefined,
    status: status || undefined,
    currency: currency || undefined,
    limit: PAGE,
    offset,
  });
  const ids = useMemo(() => accounts.data?.items.map((a) => a.id) ?? [], [accounts.data]);
  const balances = useBalances({ account_id: ids, limit: PAGE }, ids.length > 0);
  const balanceOf = useMemo(
    () => new Map(balances.data?.items.map((b) => [b.account_id, b]) ?? []),
    [balances.data],
  );

  return (
    <>
      <PageHeader
        icon={<Users className="size-5" />}
        title="Accounts"
        description="Customer accounts, their status and their ledger balance."
        actions={
          <Button variant="primary" icon={Plus} onClick={() => setOpening(true)}>
            Open account
          </Button>
        }
      />
      <AccountCounts />
      <Card
        className="mt-4"
        bodyClassName="p-0"
      >
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-4 py-3">
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative w-64 max-w-full">
              <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-ink-3" aria-hidden />
              <input
                value={term}
                onChange={(e) => setTerm(e.target.value)}
                aria-label="Search by owner name"
                placeholder="Search owner name…"
                className="input h-8 pl-8 text-[13px]"
              />
            </div>
            <Select
              aria-label="Currency"
              value={currency}
              onChange={(e) => setCurrency(e.target.value as Currency | "")}
              className="h-8 w-40 text-[13px]"
            >
              <option value="">All currencies</option>
              {CURRENCIES.map((c) => (
                <option key={c}>{c}</option>
              ))}
            </Select>
          </div>
          <Segmented
            size="sm"
            label="Status"
            value={status}
            onChange={setStatus}
            options={[
              { value: "", label: "All" },
              { value: "ACTIVE", label: "Active" },
              { value: "FROZEN", label: "Frozen" },
              { value: "CLOSED", label: "Closed" },
            ]}
          />
        </div>
        {accounts.isPending ? (
          <LoadingBlock rows={10} />
        ) : !accounts.data ? (
          <ErrorState error={accounts.error} onRetry={() => void accounts.refetch()} />
        ) : (
          <>
            <DataTable
              caption="Accounts"
              stale={accounts.isPlaceholderData}
              rows={accounts.data.items}
              rowKey={(a) => a.id}
              onRowClick={(a) => navigate(`/accounts/${a.id}`)}
              empty={
                <EmptyState title={q ? `No account owner matches “${q}”` : "No accounts match"}>
                  Clear the filters or open a new account.
                </EmptyState>
              }
              columns={[
                {
                  key: "owner",
                  header: "Owner",
                  cell: (a) => (
                    <div className="min-w-0">
                      <div className="truncate font-medium text-ink">{a.owner_name}</div>
                      <IdChip id={a.id} />
                    </div>
                  ),
                },
                { key: "currency", header: "Currency", cell: (a) => <span className="text-ink-2">{a.currency}</span> },
                { key: "status", header: "Status", cell: (a) => <StatusBadge status={a.status} /> },
                {
                  key: "balance",
                  header: "Balance",
                  align: "right",
                  cell: (a) => {
                    const balance = balanceOf.get(a.id);
                    if (balance) return <Money amount={balance.balance} currency={balance.currency} />;
                    return <span className="text-ink-3">{balances.isPending ? "…" : <Money amount={0} currency={a.currency} />}</span>;
                  },
                },
                {
                  key: "opened",
                  header: "Opened",
                  hideBelow: "md",
                  cell: (a) => <span className="num text-xs text-ink-2">{formatDateTime(a.created_at)}</span>,
                },
              ]}
            />
            <Pagination
              offset={offset}
              limit={PAGE}
              count={accounts.data.items.length}
              total={accounts.data.total}
              onChange={(next) => setOffset(String(next))}
            />
          </>
        )}
      </Card>
      <OpenAccountDrawer open={opening} onClose={() => setOpening(false)} />
    </>
  );
}

function AccountCounts() {
  const all = useAccounts({ limit: 1 });
  const active = useAccounts({ status: "ACTIVE", limit: 1 });
  const frozen = useAccounts({ status: "FROZEN", limit: 1 });
  const holdings = useBalances({ kind: "CUSTOMER", limit: 1 });
  const { defaultCurrency } = useSettings();
  const primary = holdings.data?.totals.find((t) => t.currency === defaultCurrency);
  return (
    <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
      <StatTile label="Accounts" value={formatNumber(all.data?.total ?? 0)} loading={all.isPending} />
      <StatTile label="Active" value={formatNumber(active.data?.total ?? 0)} loading={active.isPending} context="can send and receive" />
      <StatTile label="Frozen" value={formatNumber(frozen.data?.total ?? 0)} loading={frozen.isPending} context="no debits allowed" />
      <StatTile
        label={`Held in ${defaultCurrency}`}
        loading={holdings.isPending}
        value={<Money amount={primary?.customer_balance ?? 0} currency={defaultCurrency} />}
        context={`${formatNumber(primary?.customer_accounts ?? 0)} accounts with a balance`}
      />
    </div>
  );
}

function OpenAccountDrawer({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { defaultCurrency } = useSettings();
  const [owner, setOwner] = useState("");
  const [currency, setCurrency] = useState<Currency>(defaultCurrency);
  const create = useCreateAccount();
  const navigate = useNavigate();

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!owner.trim()) return;
    create.mutate(
      { owner_name: owner.trim(), currency },
      {
        onSuccess: (account) => {
          setOwner("");
          create.reset();
          onClose();
          navigate(`/accounts/${account.id}`);
        },
      },
    );
  };

  return (
    <Drawer open={open} onClose={onClose} title="Open account" subtitle="Publishes account.opened on the event bus">
      <form onSubmit={submit} className="space-y-4">
        <Field label="Owner name" htmlFor="owner" error={create.error?.message}>
          <input
            id="owner"
            className="input"
            required
            maxLength={200}
            autoFocus
            value={owner}
            onChange={(e) => setOwner(e.target.value)}
            placeholder="Kim Min-jun"
          />
        </Field>
        <Field label="Currency" htmlFor="currency" hint="Fixed for the life of the account">
          <Select id="currency" value={currency} onChange={(e) => setCurrency(e.target.value as Currency)}>
            {CURRENCIES.map((c) => (
              <option key={c}>{c}</option>
            ))}
          </Select>
        </Field>
        <div className="flex justify-end gap-2 pt-2">
          <Button onClick={onClose}>Cancel</Button>
          <Button type="submit" variant="primary" icon={Plus} loading={create.isPending} disabled={!owner.trim()}>
            Open account
          </Button>
        </div>
      </form>
    </Drawer>
  );
}
