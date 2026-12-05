import { clsx } from "clsx";
import { CircleExclamationPoint, Inbox, RefreshCw } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import type { ReactNode } from "react";

import { ApiError } from "@/lib/api";

import { Button } from "./controls";

export function EmptyState({
  icon: Icon = Inbox,
  title,
  children,
  action,
  className,
}: {
  icon?: LucideIcon;
  title: string;
  children?: ReactNode;
  action?: ReactNode;
  className?: string;
}) {
  return (
    <div className={clsx("flex flex-col items-center justify-center px-6 py-10 text-center", className)}>
      <div className="mb-3 grid size-10 place-items-center rounded-full border border-line bg-raised text-ink-3">
        <Icon className="size-5" aria-hidden />
      </div>
      <p className="text-[13px] font-medium text-ink">{title}</p>
      {children && <div className="mt-1 max-w-sm text-xs text-ink-3">{children}</div>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

export function ErrorState({
  error,
  onRetry,
  className,
}: {
  error: unknown;
  onRetry?: () => void;
  className?: string;
}) {
  const message = error instanceof Error ? error.message : "Something went wrong";
  const requestId = error instanceof ApiError ? error.requestId : null;
  return (
    <div
      role="alert"
      className={clsx(
        "flex flex-col items-center justify-center gap-2 px-6 py-8 text-center",
        className,
      )}
    >
      <CircleExclamationPoint className="size-6 text-critical-ink" aria-hidden />
      <p className="text-[13px] font-medium text-ink">Could not load this data</p>
      <p className="max-w-md text-xs text-ink-2">{message}</p>
      {requestId && <p className="font-mono text-[11px] text-ink-3">request {requestId}</p>}
      {onRetry && (
        <Button size="sm" icon={RefreshCw} onClick={onRetry} className="mt-1">
          Retry
        </Button>
      )}
    </div>
  );
}

export function Skeleton({ className }: { className?: string }) {
  return <div className={clsx("animate-pulse rounded-md bg-raised", className)} aria-hidden />;
}

/** Initial load only. Refetches keep the previous render (see queries.ts). */
export function LoadingBlock({ rows = 4, className }: { rows?: number; className?: string }) {
  return (
    <div className={clsx("space-y-2.5 p-4", className)} aria-busy="true" aria-label="Loading">
      {Array.from({ length: rows }, (_, i) => (
        <Skeleton key={i} className="h-5" />
      ))}
    </div>
  );
}

/** Render a query's three states with one component. */
export function QueryState<T>({
  query,
  children,
  rows,
  empty,
}: {
  query: { data: T | undefined; error: unknown; isPending: boolean; refetch: () => unknown };
  children: (data: T) => ReactNode;
  rows?: number;
  empty?: (data: T) => ReactNode | null;
}) {
  if (query.isPending) return <LoadingBlock rows={rows} />;
  if (query.data === undefined) return <ErrorState error={query.error} onRetry={() => query.refetch()} />;
  const emptyView = empty?.(query.data);
  if (emptyView) return <>{emptyView}</>;
  return <>{children(query.data)}</>;
}

/** A thin banner across the top of a page. */
export function Banner({
  tone = "accent",
  icon: Icon,
  title,
  children,
  action,
}: {
  tone?: "accent" | "warn" | "critical" | "good";
  icon: LucideIcon;
  title: ReactNode;
  children?: ReactNode;
  action?: ReactNode;
}) {
  const tones = {
    accent: "border-accent/30 bg-accent/[0.07] text-link",
    warn: "border-warn/30 bg-warn/[0.07] text-warn",
    critical: "border-critical/35 bg-critical/[0.08] text-critical-ink",
    good: "border-good/30 bg-good/[0.07] text-good-ink",
  };
  return (
    <div className={clsx("flex items-start gap-3 rounded-xl border px-4 py-3", tones[tone])}>
      <Icon className="mt-0.5 size-5 shrink-0" aria-hidden />
      <div className="min-w-0 flex-1">
        <p className="text-[13px] font-semibold">{title}</p>
        {children && <div className="mt-0.5 text-xs text-ink-2">{children}</div>}
      </div>
      {action && <div className="shrink-0">{action}</div>}
    </div>
  );
}
