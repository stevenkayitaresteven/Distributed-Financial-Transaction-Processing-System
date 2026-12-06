/**
 * Status is never color alone: every badge pairs its status color with an icon
 * and a word, so it reads the same for color-blind operators and in grayscale.
 */
import { clsx } from "clsx";
import {
  CircleCheck,
  CircleDot,
  CircleExclamationPoint,
  CircleX,
  Clock,
  KeyRound,
  Lock,
  Pause,
  ShieldCheck,
  ShieldExclamationPoint,
  TriangleExclamationPoint,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import type { ReactNode } from "react";

export type Tone = "good" | "warn" | "serious" | "critical" | "neutral" | "accent";

const TONE_CLASSES: Record<Tone, string> = {
  good: "border-good/30 bg-good/10 text-good-ink",
  warn: "border-warn/30 bg-warn/10 text-warn",
  serious: "border-serious/30 bg-serious/10 text-serious",
  critical: "border-critical/35 bg-critical/12 text-critical-ink",
  neutral: "border-line-strong bg-raised text-ink-2",
  accent: "border-accent/30 bg-accent/10 text-link",
};

export const TONE_DOT: Record<Tone, string> = {
  good: "bg-good",
  warn: "bg-warn",
  serious: "bg-serious",
  critical: "bg-critical",
  neutral: "bg-ink-3",
  accent: "bg-accent",
};

export function Badge({
  tone = "neutral",
  icon: Icon,
  children,
  className,
  title,
}: {
  tone?: Tone;
  icon?: LucideIcon;
  children: ReactNode;
  className?: string;
  title?: string;
}) {
  return (
    <span
      title={title}
      className={clsx(
        "inline-flex h-6 shrink-0 items-center gap-1 rounded-full border px-2 text-[11px] font-semibold whitespace-nowrap",
        TONE_CLASSES[tone],
        className,
      )}
    >
      {Icon && <Icon className="size-3.5" aria-hidden strokeWidth={2.25} />}
      {children}
    </span>
  );
}

interface StatusSpec {
  tone: Tone;
  icon: LucideIcon;
  label: string;
}

const STATUS: Record<string, StatusSpec> = {
  // payments
  COMPLETED: { tone: "good", icon: CircleCheck, label: "Completed" },
  PENDING: { tone: "warn", icon: Clock, label: "Pending" },
  DECLINED: { tone: "critical", icon: CircleX, label: "Declined" },
  // ledger
  POSTED: { tone: "good", icon: CircleCheck, label: "Posted" },
  REJECTED: { tone: "critical", icon: CircleX, label: "Rejected" },
  // accounts
  ACTIVE: { tone: "good", icon: CircleCheck, label: "Active" },
  FROZEN: { tone: "serious", icon: Pause, label: "Frozen" },
  CLOSED: { tone: "neutral", icon: CircleX, label: "Closed" },
  // risk
  LOW: { tone: "good", icon: ShieldCheck, label: "Low" },
  MEDIUM: { tone: "warn", icon: TriangleExclamationPoint, label: "Medium" },
  HIGH: { tone: "critical", icon: ShieldExclamationPoint, label: "High" },
  // exchange mirror: connection, reconciliation, where a record stands with the ledger
  RETIRED: { tone: "neutral", icon: CircleX, label: "Retired" },
  BLOCKED: { tone: "critical", icon: ShieldExclamationPoint, label: "Blocked" },
  ERROR: { tone: "critical", icon: CircleX, label: "Error" },
  OK: { tone: "good", icon: CircleCheck, label: "OK" },
  RATE_LIMITED: { tone: "serious", icon: Pause, label: "Rate limited" },
  MATCHED: { tone: "good", icon: CircleCheck, label: "Matched" },
  CHECKING: { tone: "warn", icon: Clock, label: "Checking" },
  MISMATCH: { tone: "critical", icon: TriangleExclamationPoint, label: "Mismatch" },
  DIFFERENT: { tone: "critical", icon: TriangleExclamationPoint, label: "Different" },
  NOT_MIRRORED: { tone: "neutral", icon: CircleDot, label: "Not mirrored" },
  QUEUED: { tone: "warn", icon: Clock, label: "Queued" },
  WAITING: { tone: "warn", icon: Clock, label: "Waiting" },
  IN_OPENING: { tone: "neutral", icon: CircleCheck, label: "In opening" },
  NO_EFFECT: { tone: "neutral", icon: CircleDot, label: "No effect" },
  UNREPRESENTABLE: { tone: "serious", icon: CircleExclamationPoint, label: "Too precise" },
  CREDITED: { tone: "good", icon: CircleCheck, label: "Credited" },
  CANCELLED: { tone: "neutral", icon: CircleX, label: "Cancelled" },
  FAILED: { tone: "critical", icon: CircleX, label: "Failed" },
  SUBSCRIBED: { tone: "good", icon: CircleCheck, label: "Subscribed" },
  WAITING_FOR_KEY: { tone: "serious", icon: Lock, label: "Waiting for key" },
  // the signer
  LOCKED: { tone: "serious", icon: Lock, label: "Key locked" },
  NO_SIGNER: { tone: "serious", icon: KeyRound, label: "No usable key" },
  UNLOCKED: { tone: "good", icon: KeyRound, label: "Unlocked" },
  // audit logs
  INTACT: { tone: "good", icon: ShieldCheck, label: "Intact" },
  CHANGED: { tone: "critical", icon: ShieldExclamationPoint, label: "Changed" },
  CONNECTING: { tone: "warn", icon: Clock, label: "Connecting" },
  RECONNECTING: { tone: "warn", icon: Clock, label: "Reconnecting" },
  STOPPED: { tone: "neutral", icon: Pause, label: "Stopped" },
  // health
  ok: { tone: "good", icon: CircleCheck, label: "Operational" },
  degraded: { tone: "serious", icon: TriangleExclamationPoint, label: "Degraded" },
  down: { tone: "critical", icon: CircleX, label: "Down" },
  fail: { tone: "critical", icon: CircleX, label: "Failing" },
  unknown: { tone: "neutral", icon: CircleDot, label: "Unknown" },
};

export function statusSpec(status: string): StatusSpec {
  return STATUS[status] ?? { tone: "neutral", icon: CircleExclamationPoint, label: status };
}

export function StatusBadge({ status, label }: { status: string; label?: string }) {
  const spec = statusSpec(status);
  return (
    <Badge tone={spec.tone} icon={spec.icon}>
      {label ?? spec.label}
    </Badge>
  );
}

/** A status dot + word for dense rows. */
export function StatusDot({ status, label }: { status: string; label?: string }) {
  const spec = statusSpec(status);
  const Icon = spec.icon;
  const color = {
    good: "text-good-ink",
    warn: "text-warn",
    serious: "text-serious",
    critical: "text-critical-ink",
    neutral: "text-ink-3",
    accent: "text-link",
  }[spec.tone];
  return (
    <span className="inline-flex items-center gap-1.5 text-[13px] whitespace-nowrap text-ink">
      <Icon className={clsx("size-4", color)} aria-hidden strokeWidth={2.25} />
      {label ?? spec.label}
    </span>
  );
}
