import { ArrowRight, CreditCard } from "lucide-react";
import { useNavigate, useSearchParams } from "react-router";

import { AccountRef, KindBadge, Money } from "@/components/domain";
import { PaymentForm } from "@/components/PaymentForm";
import { StatusBadge } from "@/components/ui/Badge";
import { Card, PageHeader } from "@/components/ui/Card";
import { IdChip, Pagination, Segmented } from "@/components/ui/controls";
import { DataTable } from "@/components/ui/DataTable";
import { EmptyState, ErrorState, LoadingBlock } from "@/components/ui/feedback";
import { formatDateTime, formatDayTime, humanize } from "@/lib/format";
import { useTitle, useUrlState } from "@/lib/hooks";
import { usePayments } from "@/lib/queries";
import type { PaymentKind, PaymentStatus } from "@/lib/types";

const PAGE = 25;

export function PaymentsPage() {
  useTitle("Payments");
  const [params] = useSearchParams();
  const [status, setStatus] = useUrlState<PaymentStatus | "">("status", "");
  const [kind, setKind] = useUrlState<PaymentKind | "">("type", "");
  const [offsetText, setOffset] = useUrlState<string>("offset", "0");
  const offset = Number(offsetText) || 0;
  const navigate = useNavigate();

  const payments = usePayments({
    status: status || undefined,
    kind: kind || undefined,
    limit: PAGE,
    offset,
  });

  return (
    <>
      <PageHeader
        icon={<CreditCard className="size-5" />}
        title="Payments"
        description="Create a transfer or deposit and watch it settle. Every payment is accepted, scored, posted to the ledger, then completed or declined."
      />
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <Card className="self-start xl:col-span-4" title="New payment" subtitle="Sent through the API gateway with an idempotency key">
          <PaymentForm
            initialKind={params.get("kind") === "DEPOSIT" ? "DEPOSIT" : "TRANSFER"}
            initialFrom={params.get("from") ?? ""}
            initialTo={params.get("to") ?? ""}
          />
        </Card>
        <Card
          className="xl:col-span-8"
          title="All payments"
          subtitle="Newest first"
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
                ]}
              />
              <Segmented
                size="sm"
                label="Status"
                value={status}
                onChange={setStatus}
                options={[
                  { value: "", label: "Any" },
                  { value: "COMPLETED", label: "Completed" },
                  { value: "PENDING", label: "Pending" },
                  { value: "DECLINED", label: "Declined" },
                ]}
              />
            </>
          }
        >
          {payments.isPending ? (
            <LoadingBlock rows={10} />
          ) : !payments.data ? (
            <ErrorState error={payments.error} onRetry={() => void payments.refetch()} />
          ) : (
            <>
              <DataTable
                caption="Payments"
                stale={payments.isPlaceholderData}
                rows={payments.data.items}
                rowKey={(p) => p.id}
                onRowClick={(p) => navigate(`/payments/${p.id}`)}
                empty={<EmptyState title="No payments match">Change the filters, or create a payment.</EmptyState>}
                columns={[
                  {
                    key: "id",
                    header: "Payment",
                    cell: (p) => (
                      <span className="flex flex-col items-start">
                        <IdChip id={p.id} to={`/payments/${p.id}`} />
                        <span className="num text-[11px] whitespace-nowrap text-ink-3" title={formatDateTime(p.created_at)}>
                          {formatDayTime(p.created_at)}
                        </span>
                      </span>
                    ),
                  },
                  { key: "kind", header: "Type", cell: (p) => <KindBadge kind={p.kind} />, hideBelow: "2xl" },
                  {
                    key: "route",
                    header: "From → To",
                    // Takes the free width and truncates names instead of widening the table.
                    className: "w-full max-w-0 min-w-56",
                    cell: (p) => (
                      <span className="flex min-w-0 items-center gap-1.5">
                        <AccountRef id={p.source_account_id} />
                        <ArrowRight className="size-3 shrink-0 text-ink-3" aria-hidden />
                        <AccountRef id={p.destination_account_id} />
                      </span>
                    ),
                  },
                  { key: "amount", header: "Amount", align: "right", cell: (p) => <Money amount={p.amount} currency={p.currency} /> },
                  {
                    key: "status",
                    header: "Status",
                    cell: (p) => (
                      <span className="flex flex-col items-start gap-0.5">
                        <StatusBadge status={p.status} />
                        {p.decline_reason && <span className="text-[11px] whitespace-nowrap text-ink-3">{humanize(p.decline_reason)}</span>}
                      </span>
                    ),
                  },
                ]}
              />
              <Pagination
                offset={offset}
                limit={PAGE}
                count={payments.data.items.length}
                onChange={(next) => setOffset(String(next))}
              />
            </>
          )}
        </Card>
      </div>
    </>
  );
}
