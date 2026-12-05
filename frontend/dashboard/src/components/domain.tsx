/** Small, domain-aware building blocks shared by the pages. */
import { useQuery } from "@tanstack/react-query";
import { clsx } from "clsx";
import { ArrowDownToLine, ArrowLeftRight, ArrowUpFromLine, Coins, Flag, Percent, Repeat } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { Link } from "react-router";

import { Badge } from "@/components/ui/Badge";
import { api } from "@/lib/api";
import { eventName, isFailureEvent, streamMeta } from "@/lib/events";
import { formatMoney, formatScore, shortId } from "@/lib/format";
import type { Balance, RiskLevel, TransactionKind } from "@/lib/types";

/**
 * Owner names for the newest accounts, fetched once and shared: enough to label
 * table rows without one request per row. IDs outside it show short.
 */
export function useAccountDirectory() {
  return useQuery({
    queryKey: ["accounts", "directory"],
    queryFn: async ({ signal }) => {
      const page = await api.accounts({ limit: 200, newest_first: true }, signal);
      return new Map(page.items.map((account) => [account.id, account]));
    },
    staleTime: 30_000,
  });
}

/**
 * Ledger-only accounts, which the account service does not know: external
 * funding, and (Phase 4) the mirrored exchange wallets with their contra accounts.
 */
export function useSystemAccounts() {
  return useQuery({
    queryKey: ["balances", "system-accounts"],
    queryFn: async ({ signal }) => {
      const pages = await Promise.all(
        (["SYSTEM", "EXTERNAL"] as const).map((kind) => api.balances({ kind, limit: 500 }, signal)),
      );
      return new Map<string, Balance>(pages.flatMap((page) => page.items.map((b) => [b.account_id, b])));
    },
    staleTime: 60_000,
  });
}

/** "External funding · KRW", or the ledger's own label ("Binance testnet · wallet · BTC"). */
export function ledgerAccountLabel(b: Pick<Balance, "label" | "currency">): string {
  return b.label ?? `External funding · ${b.currency}`;
}

export function AccountRef({
  id,
  link = true,
  className,
}: {
  id: string | null | undefined;
  link?: boolean;
  className?: string;
}) {
  const directory = useAccountDirectory();
  const system = useSystemAccounts();
  if (!id) return <span className="text-ink-3">External</span>;
  const ledgerOnly = system.data?.get(id);
  if (ledgerOnly) {
    const [name, ...rest] = ledgerAccountLabel(ledgerOnly).split(" · ");
    return (
      <span
        className={clsx("inline-flex items-baseline gap-1.5 text-ink-2", className)}
        title={`${ledgerOnly.kind === "EXTERNAL" ? "Exchange wallet" : "System account"} ${id}`}
      >
        {name} <span className="text-[11px] text-ink-3">{rest.join(" · ")}</span>
      </span>
    );
  }
  const account = directory.data?.get(id);
  const label = account?.owner_name ?? shortId(id);
  const body = (
    <span className={clsx("inline-flex max-w-full min-w-0 items-baseline gap-1.5", className)} title={id}>
      <span className={clsx("truncate", account ? "" : "font-mono text-[12px]")}>{label}</span>
      {account && <span className="shrink-0 font-mono text-[11px] text-ink-3">{shortId(id)}</span>}
    </span>
  );
  if (!link) return body;
  return (
    <Link
      to={`/accounts/${id}`}
      onClick={(e) => e.stopPropagation()}
      className="inline-flex max-w-full min-w-0 text-ink hover:text-link hover:underline"
    >
      {body}
    </Link>
  );
}

export function Money({
  amount,
  currency,
  sign,
  className,
}: {
  amount: number;
  currency: string;
  sign?: "auto" | "always";
  className?: string;
}) {
  return <span className={clsx("whitespace-nowrap", className)}>{formatMoney(amount, currency, { sign })}</span>;
}

const KINDS: Record<TransactionKind, { label: string; icon: LucideIcon; exchange?: true }> = {
  TRANSFER: { label: "Transfer", icon: ArrowLeftRight },
  DEPOSIT: { label: "Deposit", icon: ArrowDownToLine },
  EXCHANGE_OPENING: { label: "Opening", icon: Flag, exchange: true },
  EXCHANGE_TRADE: { label: "Trade", icon: Repeat, exchange: true },
  EXCHANGE_FEE: { label: "Fee", icon: Percent, exchange: true },
  EXCHANGE_DEPOSIT: { label: "Crypto deposit", icon: ArrowDownToLine, exchange: true },
  EXCHANGE_WITHDRAWAL: { label: "Withdrawal", icon: ArrowUpFromLine, exchange: true },
};

export function isExchangeKind(kind: TransactionKind): boolean {
  return Boolean(KINDS[kind]?.exchange);
}

/** Transfer / Deposit for payments; exchange activity in the accent tone, with a coin. */
export function KindBadge({ kind }: { kind: TransactionKind }) {
  const meta = KINDS[kind] ?? { label: kind, icon: Coins };
  return (
    <Badge tone={meta.exchange ? "accent" : "neutral"} icon={meta.icon}>
      {meta.label}
    </Badge>
  );
}

const LEVEL_COLOR: Record<RiskLevel, string> = {
  LOW: "bg-good",
  MEDIUM: "bg-warn",
  HIGH: "bg-critical",
};

/** Score 0..1 as a number and a short meter in the level's color. */
export function RiskScore({ score, level }: { score: number; level: RiskLevel }) {
  return (
    <span className="inline-flex items-center gap-2" title={`Risk score ${formatScore(score)} (${level})`}>
      <span className="num w-8 text-right text-[13px] text-ink">{formatScore(score)}</span>
      <span className="h-1.5 w-14 overflow-hidden rounded-full bg-raised" aria-hidden>
        <span
          className={clsx("block h-full rounded-full", LEVEL_COLOR[level])}
          style={{ width: `${Math.max(4, Math.min(100, score * 100))}%` }}
        />
      </span>
    </span>
  );
}

/** PAYMENT_CREATED etc., in mono, with the stream's color as a leading dot. */
export function EventName({ type, stream }: { type: string; stream: string }) {
  const meta = streamMeta(stream);
  return (
    <span className="inline-flex items-center gap-2 font-mono text-[12px] whitespace-nowrap">
      <span className="size-2 shrink-0 rounded-full" style={{ background: meta.color }} aria-hidden />
      <span className={isFailureEvent(type) ? "text-critical-ink" : "text-ink"}>{eventName(type)}</span>
    </span>
  );
}

export function StreamTag({ stream }: { stream: string }) {
  const meta = streamMeta(stream);
  return (
    <span className="inline-flex items-center gap-1.5 text-xs text-ink-2">
      <span className="size-1.5 rounded-full" style={{ background: meta.color }} aria-hidden />
      {meta.label}
    </span>
  );
}
