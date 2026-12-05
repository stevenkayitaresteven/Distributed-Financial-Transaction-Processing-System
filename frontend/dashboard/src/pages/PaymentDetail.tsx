import { ArrowLeft, ArrowRight, Bell, BookOpen, Repeat, Route, ScanSearch } from "lucide-react";
import { Link, useParams } from "react-router";

import { AccountRef, KindBadge, RiskScore } from "@/components/domain";
import { JourneyTimeline } from "@/components/Journey";
import { PostingsTable } from "@/components/Postings";
import { Badge, StatusBadge, StatusDot } from "@/components/ui/Badge";
import { Card, DescriptionList } from "@/components/ui/Card";
import { IdChip } from "@/components/ui/controls";
import { EmptyState, ErrorState, LoadingBlock } from "@/components/ui/feedback";
import { ApiError } from "@/lib/api";
import { paymentIdOf } from "@/lib/events";
import { formatDateTime, formatMoney, formatMs, formatTime, humanize } from "@/lib/format";
import { useTitle } from "@/lib/hooks";
import { useLiveEvent } from "@/lib/live";
import {
  useEvents,
  useLedgerTransactions,
  useNotifications,
  usePayment,
  useRiskAssessment,
} from "@/lib/queries";
import type { PaymentDetail } from "@/lib/types";

export function PaymentDetailPage() {
  const { paymentId = "" } = useParams();
  useTitle(`Payment ${paymentId.slice(0, 8)}`);
  const payment = usePayment(paymentId);

  if (payment.isPending) return <LoadingBlock rows={8} />;
  if (!payment.data) {
    const notFound = payment.error instanceof ApiError && (payment.error.status === 404 || payment.error.status === 422);
    return (
      <Card>
        {notFound ? (
          <EmptyState title="No payment with this ID" action={<Link to="/payments" className="text-xs text-link">Back to payments</Link>}>
            <span className="font-mono">{paymentId}</span>
          </EmptyState>
        ) : (
          <ErrorState error={payment.error} onRetry={() => void payment.refetch()} />
        )}
      </Card>
    );
  }
  return <PaymentView payment={payment.data} />;
}

function PaymentView({ payment }: { payment: PaymentDetail }) {
  const settledMs =
    payment.status !== "PENDING" ? new Date(payment.updated_at).getTime() - new Date(payment.created_at).getTime() : null;
  const repeat = new URLSearchParams({ kind: payment.kind, to: payment.destination_account_id });
  if (payment.source_account_id) repeat.set("from", payment.source_account_id);

  return (
    <>
      <Link to="/payments" className="mb-3 inline-flex items-center gap-1 text-xs text-ink-2 hover:text-ink">
        <ArrowLeft className="size-3.5" /> Payments
      </Link>
      <div className="mb-5 flex flex-wrap items-end justify-between gap-4">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <KindBadge kind={payment.kind} />
            <StatusBadge status={payment.status} />
            {payment.decline_reason && <Badge tone="critical">{humanize(payment.decline_reason)}</Badge>}
          </div>
          <h1 className="mt-2 text-[32px] leading-tight font-semibold tracking-tight text-ink">
            {formatMoney(payment.amount, payment.currency)}
          </h1>
          <p className="mt-1 flex flex-wrap items-center gap-1.5 text-[13px] text-ink-2">
            <AccountRef id={payment.source_account_id} />
            <ArrowRight className="size-3.5 text-ink-3" aria-hidden />
            <AccountRef id={payment.destination_account_id} />
            {payment.description && <span className="text-ink-3">· {payment.description}</span>}
          </p>
        </div>
        <Link
          to={`/payments?${repeat}`}
          className="inline-flex h-9 items-center gap-1.5 rounded-md border border-line-strong bg-raised px-3.5 text-[13px] font-medium text-ink hover:bg-hover"
        >
          <Repeat className="size-4" /> Repeat payment
        </Link>
      </div>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <div className="flex flex-col gap-4 xl:col-span-8">
          <Card title="Details">
            <DescriptionList
              columns={3}
              items={[
                { label: "Payment ID", value: <IdChip id={payment.id} full /> },
                { label: "Created", value: formatDateTime(payment.created_at) },
                {
                  label: payment.status === "PENDING" ? "Last update" : "Settled",
                  value: (
                    <>
                      {formatDateTime(payment.updated_at)}
                      {settledMs !== null && <span className="ml-1.5 text-ink-3">({formatMs(settledMs)})</span>}
                    </>
                  ),
                },
                { label: "Currency", value: payment.currency },
                { label: "Ledger transaction", value: <IdChip id={payment.ledger_transaction_id} /> },
                { label: "Decline detail", value: payment.decline_detail ?? "—" },
              ]}
            />
          </Card>
          <JourneyCard payment={payment} />
          <LedgerCard paymentId={payment.id} />
        </div>
        <div className="flex flex-col gap-4 xl:col-span-4">
          <RiskCard paymentId={payment.id} />
          <NotificationsCard paymentId={payment.id} />
        </div>
      </div>
    </>
  );
}

function JourneyCard({ payment }: { payment: PaymentDetail }) {
  const events = useEvents({ payment_id: payment.id, limit: 50 });
  // The event log is not part of the live-invalidation map: refetch when this payment moves.
  useLiveEvent((event) => {
    if (paymentIdOf(event) === payment.id) void events.refetch();
  });
  const items = events.data?.items ?? [];

  return (
    <Card
      title="Journey"
      subtitle="Events on the bus for this payment, in order, with time since it was created"
      actions={
        items[0]?.correlation_id && (
          <Link
            to={`/events?correlation_id=${items[0].correlation_id}`}
            className="inline-flex items-center gap-1 text-xs text-link hover:underline"
          >
            <Route className="size-3.5" /> Event log
          </Link>
        )
      }
    >
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-[3fr_2fr]">
        <div>
          {events.isPending ? (
            <LoadingBlock rows={5} className="p-0" />
          ) : !events.data ? (
            <ErrorState error={events.error} onRetry={() => void events.refetch()} />
          ) : items.length ? (
            <JourneyTimeline events={items} />
          ) : (
            <p className="text-xs text-ink-3">No events found (older events may have been trimmed from the streams).</p>
          )}
        </div>
        <div>
          <div className="label-caps mb-2">Status history</div>
          <ol className="space-y-2">
            {payment.history.map((change) => (
              <li key={`${change.to_status}-${change.occurred_at}`} className="flex items-start justify-between gap-3">
                <span className="flex flex-col">
                  <StatusDot status={change.to_status} />
                  {change.reason && <span className="ml-5.5 text-[11px] text-ink-3">{humanize(change.reason)}</span>}
                </span>
                <span className="num text-xs text-ink-2">{formatTime(change.occurred_at, true)}</span>
              </li>
            ))}
          </ol>
        </div>
      </div>
    </Card>
  );
}

function LedgerCard({ paymentId }: { paymentId: string }) {
  const ledger = useLedgerTransactions({ payment_id: paymentId, limit: 5 });
  const txn = ledger.data?.items[0];
  return (
    <Card
      title="Ledger postings"
      subtitle={txn ? `Transaction ${txn.id.slice(0, 8)} · ${formatDateTime(txn.created_at)}` : "Double-entry lines written for this payment"}
      actions={txn && <StatusBadge status={txn.status} />}
    >
      {ledger.isPending ? (
        <LoadingBlock rows={3} className="p-0" />
      ) : !ledger.data ? (
        <ErrorState error={ledger.error} onRetry={() => void ledger.refetch()} />
      ) : !txn ? (
        <EmptyState icon={BookOpen} title="Not posted yet" className="py-6">
          The ledger writes postings once it consumes payment.created.
        </EmptyState>
      ) : txn.status === "REJECTED" ? (
        <p className="text-[13px] text-ink-2">
          Rejected by the ledger: <span className="text-critical-ink">{humanize(txn.reject_reason)}</span>
          {txn.reject_detail && <span className="block text-xs text-ink-3">{txn.reject_detail}</span>}
          <span className="mt-1 block text-xs text-ink-3">No postings were written, so no balance changed.</span>
        </p>
      ) : (
        <PostingsTable postings={txn.postings} currency={txn.currency} />
      )}
    </Card>
  );
}

function RiskCard({ paymentId }: { paymentId: string }) {
  const risk = useRiskAssessment(paymentId);
  const a = risk.data;
  const missing = risk.error instanceof ApiError && risk.error.status === 404;
  return (
    <Card
      title="Risk assessment"
      subtitle={a ? `${a.model_version}${a.shadow_mode ? " · shadow mode" : ""}` : "Rules engine"}
      actions={
        <Link to="/risk" className="text-xs text-link hover:underline">
          Risk Engine
        </Link>
      }
    >
      {risk.isPending ? (
        <LoadingBlock rows={4} className="p-0" />
      ) : !a ? (
        missing ? (
          <EmptyState icon={ScanSearch} title="Not scored yet" className="py-6">
            The risk service scores every payment from payment.created.
          </EmptyState>
        ) : (
          <ErrorState error={risk.error} onRetry={() => void risk.refetch()} />
        )
      ) : (
        <div className="space-y-4">
          <div className="flex items-center justify-between">
            <StatusBadge status={a.level} label={`${humanize(a.level)} risk`} />
            <RiskScore score={a.score} level={a.level} />
          </div>
          <div>
            <div className="label-caps mb-1.5">Reasons</div>
            {a.rules.length ? (
              <ul className="space-y-2">
                {a.rules.map((rule) => (
                  <li key={rule.code} className="rounded-md border border-line bg-page/60 px-3 py-2">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono text-[12px] text-ink">{rule.code}</span>
                      <span className="num text-xs text-ink-2">+{rule.weight.toFixed(2)}</span>
                    </div>
                    <p className="mt-0.5 text-xs text-ink-3">{rule.detail}</p>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-xs text-ink-3">No rule fired.</p>
            )}
          </div>
          <div>
            <div className="label-caps mb-1">Recommendation</div>
            <p className="text-[13px] text-ink">{a.recommendation}</p>
          </div>
        </div>
      )}
    </Card>
  );
}

function NotificationsCard({ paymentId }: { paymentId: string }) {
  const notes = useNotifications({ payment_id: paymentId });
  return (
    <Card title="Notifications" subtitle="Messages the notification service sent" bodyClassName="p-0">
      {notes.isPending ? (
        <LoadingBlock rows={2} />
      ) : !notes.data ? (
        <ErrorState error={notes.error} onRetry={() => void notes.refetch()} />
      ) : !notes.data.items.length ? (
        <EmptyState icon={Bell} title="None yet" className="py-6">
          Sent once the payment completes or is declined.
        </EmptyState>
      ) : (
        <ul className="divide-y divide-line/70">
          {notes.data.items.map((n) => (
            <li key={n.id} className="px-4 py-3">
              <div className="flex items-center justify-between gap-2">
                <span className="font-mono text-[11px] text-ink-2">{n.kind}</span>
                <span className="num text-[11px] text-ink-3">{formatTime(n.created_at, true)}</span>
              </div>
              <p className="mt-1 text-[13px] text-ink">{n.message}</p>
              <p className="mt-0.5 text-xs text-ink-3">
                to <AccountRef id={n.account_id} />
              </p>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
