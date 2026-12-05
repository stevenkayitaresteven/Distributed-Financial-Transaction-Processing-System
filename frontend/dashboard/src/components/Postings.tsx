/** Postings of one ledger transaction as debit and credit columns, with the Σ check. */
import { clsx } from "clsx";

import { AccountRef } from "@/components/domain";
import { formatMoney } from "@/lib/format";
import type { Posting } from "@/lib/types";

export function PostingsTable({
  postings,
  currency,
}: {
  postings: readonly Posting[];
  currency: string;
}) {
  const debits = postings
    .filter((p) => p.direction === "DEBIT")
    .reduce((acc, p) => acc + p.amount, 0);
  const credits = postings
    .filter((p) => p.direction === "CREDIT")
    .reduce((acc, p) => acc + p.amount, 0);
  const balanced = debits === credits;
  return (
    <div className="relative overflow-x-auto">
      <table className="w-full text-[13px]">
        <thead>
          <tr className="border-b border-line text-[11px] font-semibold tracking-wide text-ink-3 uppercase">
            <th scope="col" className="py-2 pr-3 text-left">
              Account
            </th>
            <th scope="col" className="px-3 py-2 text-right">
              Debit
            </th>
            <th scope="col" className="px-3 py-2 text-right">
              Credit
            </th>
            <th scope="col" className="py-2 pl-3 text-right">
              Balance after
            </th>
          </tr>
        </thead>
        <tbody>
          {postings.map((p) => (
            <tr key={p.id} className="border-b border-line/60">
              <td className="py-2 pr-3">
                <AccountRef id={p.account_id} />
              </td>
              <td className="num px-3 py-2 text-right text-ink">
                {p.direction === "DEBIT" ? formatMoney(p.amount, currency) : ""}
              </td>
              <td className="num px-3 py-2 text-right text-ink">
                {p.direction === "CREDIT"
                  ? formatMoney(p.amount, currency)
                  : ""}
              </td>
              <td className="num py-2 pl-3 text-right text-ink-2">
                {formatMoney(p.balance_after, currency)}
              </td>
            </tr>
          ))}
        </tbody>
        <tfoot>
          <tr className="text-xs">
            <th
              scope="row"
              className="py-2 pr-3 text-left font-medium text-ink-2"
            >
              Σ{" "}
              <span
                className={clsx(
                  "ml-1 font-semibold",
                  balanced ? "text-good-ink" : "text-critical-ink",
                )}
              >
                {balanced ? "balanced" : "unbalanced"}
              </span>
            </th>
            <td className="num px-3 py-2 text-right font-semibold text-ink">
              {formatMoney(debits, currency)}
            </td>
            <td className="num px-3 py-2 text-right font-semibold text-ink">
              {formatMoney(credits, currency)}
            </td>
            <td />
          </tr>
        </tfoot>
      </table>
    </div>
  );
}
