import { clsx } from "clsx";
import type { LucideIcon } from "lucide-react";
import type { ReactNode } from "react";

import { Skeleton } from "./feedback";

/**
 * A headline number: label (sentence case), value (proportional figures),
 * an optional context line and an optional trend (sparkline).
 */
export function StatTile({
  label,
  value,
  context,
  icon: Icon,
  trend,
  loading,
  hero = false,
  className,
}: {
  label: string;
  value: ReactNode;
  context?: ReactNode;
  icon?: LucideIcon;
  trend?: ReactNode;
  loading?: boolean;
  hero?: boolean;
  className?: string;
}) {
  return (
    <div
      className={clsx(
        "relative flex min-w-0 flex-col justify-between gap-3 overflow-hidden rounded-xl border border-line bg-surface p-4",
        className,
      )}
    >
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-medium text-ink-2">{label}</span>
        {Icon && <Icon className="size-4 shrink-0 text-ink-3" aria-hidden />}
      </div>
      <div className="min-w-0">
        {loading ? (
          <Skeleton className={hero ? "h-12 w-48" : "h-8 w-28"} />
        ) : (
          <div
            className={clsx(
              "truncate font-semibold tracking-tight text-ink",
              hero ? "text-[44px] leading-[1.05]" : "text-[26px] leading-tight",
            )}
          >
            {value}
          </div>
        )}
        {context && <div className="mt-1 truncate text-xs text-ink-3">{context}</div>}
      </div>
      {trend && <div className="-mx-1 -mb-1 h-10">{trend}</div>}
    </div>
  );
}

/** Up/down change with direction-aware meaning (is up good?). */
export function Delta({
  value,
  upIsGood = true,
  suffix = "",
}: {
  value: number | null;
  upIsGood?: boolean;
  suffix?: string;
}) {
  if (value === null || !Number.isFinite(value)) return <span className="text-ink-3">—</span>;
  const good = value === 0 ? null : (value > 0) === upIsGood;
  return (
    <span
      className={clsx(
        "font-medium",
        good === null ? "text-ink-2" : good ? "text-good-ink" : "text-critical-ink",
      )}
    >
      {value > 0 ? "▲" : value < 0 ? "▼" : "■"} {Math.abs(value).toFixed(1)}
      {suffix}
    </span>
  );
}
