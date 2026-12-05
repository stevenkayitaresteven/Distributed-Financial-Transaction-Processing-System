import { clsx } from "clsx";
import { Check, Copy, Loader } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { useState } from "react";
import type { ButtonHTMLAttributes, ReactNode, SelectHTMLAttributes } from "react";
import { Link } from "react-router";

type Variant = "primary" | "secondary" | "ghost" | "danger";

const VARIANTS: Record<Variant, string> = {
  primary:
    "bg-accent-strong text-white hover:bg-accent-hover border border-accent/40 shadow-[0_0_0_1px_rgba(51,140,237,0.15),0_8px_20px_-8px_rgba(51,140,237,0.55)]",
  secondary: "border border-line-strong bg-raised text-ink hover:bg-hover hover:border-ink-3",
  ghost: "text-ink-2 hover:bg-raised hover:text-ink",
  danger: "border border-critical/40 bg-critical/12 text-critical-ink hover:bg-critical/20",
};

export function Button({
  variant = "secondary",
  size = "md",
  icon: Icon,
  loading,
  children,
  className,
  disabled,
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: Variant;
  size?: "sm" | "md";
  icon?: LucideIcon;
  loading?: boolean;
}) {
  return (
    <button
      type="button"
      disabled={disabled || loading}
      className={clsx(
        "inline-flex items-center justify-center gap-1.5 rounded-md font-medium whitespace-nowrap transition-colors disabled:cursor-not-allowed disabled:opacity-50",
        size === "sm" ? "h-8 px-2.5 text-xs" : "h-9 px-3.5 text-[13px]",
        VARIANTS[variant],
        className,
      )}
      {...props}
    >
      {loading ? (
        <Loader className="size-4 animate-spin" aria-hidden />
      ) : (
        Icon && <Icon className="size-4" aria-hidden />
      )}
      {children}
    </button>
  );
}

export function Field({
  label,
  hint,
  error,
  children,
  htmlFor,
  className,
}: {
  label: string;
  hint?: ReactNode;
  error?: ReactNode;
  children: ReactNode;
  htmlFor?: string;
  className?: string;
}) {
  return (
    <div className={clsx("flex min-w-0 flex-col gap-1.5", className)}>
      <label htmlFor={htmlFor} className="text-xs font-medium text-ink-2">
        {label}
      </label>
      {children}
      {error ? (
        <p className="text-xs text-critical-ink" role="alert">
          {error}
        </p>
      ) : (
        hint && <p className="text-xs text-ink-3">{hint}</p>
      )}
    </div>
  );
}

export function Select({
  className,
  children,
  ...props
}: SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <select className={clsx("input cursor-pointer pr-8", className)} {...props}>
      {children}
    </select>
  );
}

/** One choice out of a few: time windows, chart/table views. */
export function Segmented<T extends string | number>({
  value,
  options,
  onChange,
  label,
  size = "md",
}: {
  value: T;
  options: { value: T; label: string }[];
  onChange: (value: T) => void;
  label: string;
  size?: "sm" | "md";
}) {
  return (
    <div
      role="radiogroup"
      aria-label={label}
      className="inline-flex rounded-md border border-line-strong bg-page p-0.5"
    >
      {options.map((option) => {
        const selected = option.value === value;
        return (
          <button
            key={String(option.value)}
            type="button"
            role="radio"
            aria-checked={selected}
            onClick={() => onChange(option.value)}
            className={clsx(
              "rounded px-2.5 font-medium transition-colors",
              size === "sm" ? "h-6 text-[11px]" : "h-7 text-xs",
              selected ? "bg-raised text-ink shadow-sm" : "text-ink-3 hover:text-ink",
            )}
          >
            {option.label}
          </button>
        );
      })}
    </div>
  );
}

/** A UUID shown short, copyable, optionally a link to its page. */
export function IdChip({ id, to, full = false }: { id: string | null | undefined; to?: string; full?: boolean }) {
  const [copied, setCopied] = useState(false);
  if (!id) return <span className="text-ink-3">—</span>;
  const text = full ? id : id.slice(0, 8);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(id);
      setCopied(true);
      setTimeout(() => setCopied(false), 1200);
    } catch {
      // Clipboard needs a secure context; the full ID is still in the title.
    }
  };
  return (
    <span className="group inline-flex items-center gap-1 font-mono text-[12px]" title={id}>
      {to ? (
        <Link to={to} className="text-link hover:underline" onClick={(e) => e.stopPropagation()}>
          {text}
        </Link>
      ) : (
        <span className="text-ink-2">{text}</span>
      )}
      <button
        type="button"
        onClick={(e) => {
          e.stopPropagation();
          void copy();
        }}
        className="rounded p-0.5 text-ink-3 opacity-0 transition-opacity group-hover:opacity-100 hover:text-ink focus:opacity-100"
        aria-label={`Copy ${id}`}
      >
        {copied ? <Check className="size-3" /> : <Copy className="size-3" />}
      </button>
    </span>
  );
}

export function Pagination({
  offset,
  limit,
  count,
  total,
  onChange,
}: {
  offset: number;
  limit: number;
  /** Rows on this page. */
  count: number;
  /** Known total, when the API returns one. */
  total?: number;
  onChange: (offset: number) => void;
}) {
  const hasNext = total !== undefined ? offset + count < total : count === limit;
  const from = count ? offset + 1 : 0;
  return (
    <div className="flex items-center justify-between gap-3 border-t border-line px-4 py-2.5 text-xs text-ink-3">
      <span className="num">
        {from.toLocaleString()}–{(offset + count).toLocaleString()}
        {total !== undefined && ` of ${total.toLocaleString()}`}
      </span>
      <div className="flex gap-2">
        <Button size="sm" variant="secondary" disabled={offset === 0} onClick={() => onChange(Math.max(0, offset - limit))}>
          Previous
        </Button>
        <Button size="sm" variant="secondary" disabled={!hasNext} onClick={() => onChange(offset + limit)}>
          Next
        </Button>
      </div>
    </div>
  );
}
