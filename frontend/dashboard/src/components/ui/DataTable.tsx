import { clsx } from "clsx";
import type { ReactNode } from "react";

export interface Column<T> {
  key: string;
  header: ReactNode;
  cell: (row: T) => ReactNode;
  align?: "left" | "right" | "center";
  className?: string;
  /** Hide below this breakpoint to keep narrow screens readable. */
  hideBelow?: "sm" | "md" | "lg" | "xl" | "2xl";
}

const HIDE = { sm: "hidden sm:table-cell", md: "hidden md:table-cell", lg: "hidden lg:table-cell", xl: "hidden xl:table-cell", "2xl": "hidden 2xl:table-cell" };

export function DataTable<T>({
  columns,
  rows,
  rowKey,
  onRowClick,
  empty,
  dense = false,
  stale = false,
  caption,
  rowClassName,
}: {
  columns: Column<T>[];
  rows: readonly T[];
  rowKey: (row: T) => string;
  onRowClick?: (row: T) => void;
  empty?: ReactNode;
  dense?: boolean;
  /** Refetching with a different filter: dim the old rows instead of flashing a skeleton. */
  stale?: boolean;
  caption?: string;
  rowClassName?: (row: T) => string | undefined;
}) {
  if (!rows.length && empty) return <>{empty}</>;
  return (
    <div className={clsx("relative overflow-x-auto transition-opacity", stale && "opacity-60")}>
      <table className="w-full border-collapse text-left text-[13px]">
        {caption && <caption className="sr-only">{caption}</caption>}
        <thead>
          <tr className="border-b border-line">
            {columns.map((column) => (
              <th
                key={column.key}
                scope="col"
                className={clsx(
                  "px-4 py-2.5 text-[11px] font-semibold tracking-wide whitespace-nowrap text-ink-3 uppercase",
                  column.align === "right" && "text-right",
                  column.align === "center" && "text-center",
                  column.hideBelow && HIDE[column.hideBelow],
                )}
              >
                {column.header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr
              key={rowKey(row)}
              onClick={onRowClick ? () => onRowClick(row) : undefined}
              onKeyDown={
                onRowClick
                  ? (e) => {
                      if (e.key === "Enter") onRowClick(row);
                    }
                  : undefined
              }
              tabIndex={onRowClick ? 0 : undefined}
              className={clsx(
                "border-b border-line/70 last:border-0",
                onRowClick && "cursor-pointer transition-colors hover:bg-raised/70 focus-visible:bg-raised",
                rowClassName?.(row),
              )}
            >
              {columns.map((column) => (
                <td
                  key={column.key}
                  className={clsx(
                    "px-4 align-middle",
                    dense ? "py-2" : "py-2.5",
                    column.align === "right" && "num text-right whitespace-nowrap",
                    column.align === "center" && "text-center",
                    column.hideBelow && HIDE[column.hideBelow],
                    column.className,
                  )}
                >
                  {column.cell(row)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
