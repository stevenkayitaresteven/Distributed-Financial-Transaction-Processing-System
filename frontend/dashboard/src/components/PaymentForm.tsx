/**
 * Create a transfer or a deposit. One Idempotency-Key per intent: resubmitting
 * the same form after a network error reuses it (no double charge); editing any
 * field starts a new intent.
 */
import { clsx } from "clsx";
import { ArrowDownToLine, ArrowLeftRight, ArrowRight, ArrowUpDown, Send } from "lucide-react";
import { useEffect, useId, useMemo, useState } from "react";
import type { FormEvent } from "react";
import { Link } from "react-router";

import { useAccountDirectory } from "@/components/domain";
import { StatusBadge } from "@/components/ui/Badge";
import { Button, Field, IdChip, Segmented, Select } from "@/components/ui/controls";
import { ApiError, newIdempotencyKey } from "@/lib/api";
import { CURRENCIES, CURRENCY_SYMBOLS, formatDateTime, formatMoney, humanize, parseMoney, shortId } from "@/lib/format";
import { useBalance, useCreateDeposit, useCreateTransfer, usePayment } from "@/lib/queries";
import { useSettings } from "@/lib/settings";
import type { Account, Currency, Payment, PaymentKind } from "@/lib/types";

export function AccountSelect({
  id,
  value,
  onChange,
  exclude,
  currency,
}: {
  id: string;
  value: string;
  onChange: (id: string) => void;
  exclude?: string;
  currency?: Currency;
}) {
  const directory = useAccountDirectory();
  const accounts = useMemo(() => {
    const all = [...(directory.data?.values() ?? [])].filter((a) => a.id !== exclude);
    const matching = currency ? all.filter((a) => a.currency === currency || a.id === value) : all;
    return matching.sort((a, b) => a.owner_name.localeCompare(b.owner_name));
  }, [directory.data, exclude, currency, value]);
  const known = !value || accounts.some((a) => a.id === value);

  return (
    <Select id={id} value={value} onChange={(e) => onChange(e.target.value)} disabled={directory.isPending}>
      <option value="">{directory.isPending ? "Loading accounts…" : "Choose an account"}</option>
      {!known && <option value={value}>Account {shortId(value)}</option>}
      {accounts.map((a) => (
        <option key={a.id} value={a.id}>
          {a.owner_name} · {a.currency} · {shortId(a.id)}
          {a.status !== "ACTIVE" ? ` (${a.status.toLowerCase()})` : ""}
        </option>
      ))}
    </Select>
  );
}

function BalanceHint({ accountId }: { accountId: string }) {
  const balance = useBalance(accountId || undefined);
  if (!accountId) return null;
  if (balance.isPending) return <>Balance …</>;
  if (!balance.data) return <>No ledger balance yet</>;
  return (
    <>
      Balance <span className="num text-ink-2">{formatMoney(balance.data.balance, balance.data.currency)}</span>
    </>
  );
}

export function PaymentForm({
  initialKind = "TRANSFER",
  allowKinds = ["TRANSFER", "DEPOSIT"],
  initialFrom = "",
  initialTo = "",
  onCreated,
  compact = false,
}: {
  initialKind?: PaymentKind;
  allowKinds?: PaymentKind[];
  initialFrom?: string;
  initialTo?: string;
  onCreated?: (payment: Payment) => void;
  compact?: boolean;
}) {
  const formId = useId();
  const { defaultCurrency } = useSettings();
  const directory = useAccountDirectory();
  const [kind, setKind] = useState<PaymentKind>(initialKind);
  const [from, setFrom] = useState(initialFrom);
  const [to, setTo] = useState(initialTo);
  const [amountText, setAmountText] = useState("");
  const [manualCurrency, setManualCurrency] = useState<Currency>(defaultCurrency);
  const [description, setDescription] = useState("");
  const [idempotencyKey, setIdempotencyKey] = useState(newIdempotencyKey);
  const [created, setCreated] = useState<Payment | null>(null);
  const [touched, setTouched] = useState(false);

  const transfer = useCreateTransfer();
  const deposit = useCreateDeposit();
  const mutation = kind === "TRANSFER" ? transfer : deposit;

  const destination: Account | undefined = directory.data?.get(to);
  const source: Account | undefined = directory.data?.get(from);
  // Money moves in the destination account's currency; the API rejects a mismatch.
  const currency: Currency = destination?.currency ?? source?.currency ?? manualCurrency;
  const amount = parseMoney(amountText, currency);

  // Any edit is a new intent with a new key.
  const edit = <T,>(setter: (value: T) => void) => (value: T) => {
    setter(value);
    setIdempotencyKey(newIdempotencyKey());
    mutation.reset();
  };

  useEffect(() => setFrom(initialFrom), [initialFrom]);
  useEffect(() => setTo(initialTo), [initialTo]);

  const errors = {
    from: kind === "TRANSFER" && !from ? "Choose the paying account" : null,
    to: !to ? "Choose the receiving account" : kind === "TRANSFER" && from === to ? "Choose two different accounts" : null,
    amount: !amountText
      ? "Enter an amount"
      : amount === null
        ? `Not a valid ${currency} amount${currency === "KRW" || currency === "JPY" ? " (whole units)" : " (max 2 decimals)"}`
        : null,
  };
  const valid = !errors.from && !errors.to && !errors.amount;

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setTouched(true);
    if (!valid || amount === null) return;
    const done = {
      onSuccess: (payment: Payment) => {
        setCreated(payment);
        onCreated?.(payment);
        setAmountText("");
        setDescription("");
        setTouched(false);
        setIdempotencyKey(newIdempotencyKey());
      },
    };
    if (kind === "TRANSFER") {
      transfer.mutate(
        {
          body: { source_account_id: from, destination_account_id: to, amount, currency, description: description || null },
          idempotencyKey,
        },
        done,
      );
    } else {
      deposit.mutate({ body: { account_id: to, amount, currency, description: description || null }, idempotencyKey }, done);
    }
  };

  const error = mutation.error;

  return (
    <form onSubmit={submit} noValidate className="space-y-4">
      {allowKinds.length > 1 && (
        <Segmented
          label="Payment type"
          value={kind}
          onChange={edit(setKind)}
          options={[
            { value: "TRANSFER", label: "Transfer" },
            { value: "DEPOSIT", label: "Deposit" },
          ]}
        />
      )}
      <div className={clsx("grid gap-4", compact ? "grid-cols-1 md:grid-cols-2" : "grid-cols-1")}>
        {kind === "TRANSFER" ? (
          <Field
            label="From account"
            htmlFor={`${formId}-from`}
            error={touched ? errors.from : null}
            hint={<BalanceHint accountId={from} />}
          >
            <AccountSelect id={`${formId}-from`} value={from} onChange={edit(setFrom)} exclude={to} currency={destination?.currency} />
          </Field>
        ) : (
          <Field label="From" hint="Outside money (e.g. a bank top-up), booked against the external funding account">
            <div className="input flex items-center gap-2 text-ink-2">
              <ArrowDownToLine className="size-4" aria-hidden /> External funding
            </div>
          </Field>
        )}
        <Field
          label="To account"
          htmlFor={`${formId}-to`}
          error={touched ? errors.to : null}
          hint={<BalanceHint accountId={to} />}
        >
          <AccountSelect id={`${formId}-to`} value={to} onChange={edit(setTo)} exclude={kind === "TRANSFER" ? from : undefined} currency={source?.currency} />
        </Field>
      </div>
      {kind === "TRANSFER" && (from || to) && (
        <button
          type="button"
          onClick={edit(() => {
            setFrom(to);
            setTo(from);
          })}
          className="-mt-2 inline-flex items-center gap-1.5 self-start text-xs text-ink-2 hover:text-ink"
        >
          <ArrowUpDown className="size-3.5" aria-hidden /> Swap from and to
        </button>
      )}
      <div className="grid grid-cols-[1fr_auto] gap-3">
        <Field label="Amount" htmlFor={`${formId}-amount`} error={touched ? errors.amount : null}>
          <div className="relative">
            <span className="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-ink-3">{CURRENCY_SYMBOLS[currency]}</span>
            <input
              id={`${formId}-amount`}
              inputMode="decimal"
              autoComplete="off"
              className="input num pl-7"
              placeholder={currency === "KRW" || currency === "JPY" ? "100,000" : "1,000.00"}
              value={amountText}
              onChange={(e) => edit(setAmountText)(e.target.value)}
            />
          </div>
        </Field>
        <Field label="Currency" htmlFor={`${formId}-currency`}>
          <Select
            id={`${formId}-currency`}
            value={currency}
            disabled={Boolean(destination || source)}
            title={destination || source ? "Set by the account's currency" : undefined}
            onChange={(e) => edit(setManualCurrency)(e.target.value as Currency)}
            className="w-24"
          >
            {CURRENCIES.map((c) => (
              <option key={c}>{c}</option>
            ))}
          </Select>
        </Field>
      </div>
      {!compact && (
        <Field label="Description" htmlFor={`${formId}-description`} hint="Optional, shown on the payment">
          <input
            id={`${formId}-description`}
            className="input"
            maxLength={140}
            value={description}
            onChange={(e) => edit(setDescription)(e.target.value)}
            placeholder="Invoice 2026-114"
          />
        </Field>
      )}
      {error && (
        <div role="alert" className="rounded-md border border-critical/35 bg-critical/10 px-3 py-2 text-xs text-critical-ink">
          {error.message}
          {error instanceof ApiError && error.requestId && (
            <span className="mt-0.5 block font-mono text-[11px] text-ink-3">request {error.requestId}</span>
          )}
          {error instanceof ApiError && error.status === 0 && (
            <span className="mt-0.5 block text-ink-2">Submitting again is safe: it reuses the same idempotency key.</span>
          )}
        </div>
      )}
      <div className="flex items-center justify-between gap-3">
        <span className="truncate font-mono text-[11px] text-ink-3" title="Idempotency-Key sent with this payment">
          key {shortId(idempotencyKey)}
        </span>
        <Button type="submit" variant="primary" icon={kind === "TRANSFER" ? Send : ArrowDownToLine} loading={mutation.isPending}>
          {kind === "TRANSFER" ? "Send transfer" : "Deposit"}
          {amount !== null && ` ${formatMoney(amount, currency)}`}
        </Button>
      </div>
      {created && <CreatedPayment payment={created} />}
    </form>
  );
}

/** The payment just created, its status following along as it settles. */
function CreatedPayment({ payment }: { payment: Payment }) {
  const live = usePayment(payment.id);
  const current = live.data ?? payment;
  return (
    <div role="status" className="rounded-lg border border-line-strong bg-page/70 p-3">
      <div className="flex items-center justify-between gap-2">
        <span className="flex items-center gap-2 text-[13px] font-medium text-ink">
          {current.kind === "TRANSFER" ? <ArrowLeftRight className="size-4 text-ink-3" /> : <ArrowDownToLine className="size-4 text-ink-3" />}
          {formatMoney(current.amount, current.currency)}
        </span>
        <StatusBadge status={current.status} />
      </div>
      <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs">
        <dt className="text-ink-3">Payment ID</dt>
        <dd>
          <IdChip id={current.id} to={`/payments/${current.id}`} full />
        </dd>
        <dt className="text-ink-3">Created</dt>
        <dd className="text-ink-2">{formatDateTime(current.created_at)}</dd>
        {current.decline_reason && (
          <>
            <dt className="text-ink-3">Reason</dt>
            <dd className="text-critical-ink">{humanize(current.decline_reason)}</dd>
          </>
        )}
      </dl>
      <Link to={`/payments/${current.id}`} className="mt-2 inline-flex items-center gap-1 text-xs text-link hover:underline">
        Follow it through the pipeline <ArrowRight className="size-3" />
      </Link>
    </div>
  );
}
