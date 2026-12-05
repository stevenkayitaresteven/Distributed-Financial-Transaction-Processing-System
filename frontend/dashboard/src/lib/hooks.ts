import { useCallback, useEffect, useState } from "react";
import { useSearchParams } from "react-router";

/** The current time, refreshed on an interval: keeps "5 s ago" labels honest. */
export function useNow(intervalMs = 5_000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), intervalMs);
    return () => clearInterval(timer);
  }, [intervalMs]);
  return now;
}

export function useTitle(title: string): void {
  useEffect(() => {
    document.title = `${title} · DFTPS`;
  }, [title]);
}

/**
 * A piece of page state kept in the URL (?key=value), so filters survive a
 * reload and a link can be shared. Empty values drop the key.
 */
export function useUrlState<T extends string>(key: string, fallback: T): [T, (value: T) => void] {
  const [params, setParams] = useSearchParams();
  const value = (params.get(key) as T | null) ?? fallback;
  const set = useCallback(
    (next: T) =>
      setParams(
        (current) => {
          const copy = new URLSearchParams(current);
          if (next === fallback || next === "") copy.delete(key);
          else copy.set(key, next);
          if (key !== "offset") copy.delete("offset"); // a new filter starts at page one
          return copy;
        },
        { replace: true },
      ),
    [key, fallback, setParams],
  );
  return [value, set];
}

/** Set several URL keys in one navigation (separate setters in one tick would overwrite each other). */
export function useUrlPatch(): (patch: Record<string, string>) => void {
  const [, setParams] = useSearchParams();
  return useCallback(
    (patch: Record<string, string>) =>
      setParams(
        (current) => {
          const copy = new URLSearchParams(current);
          for (const [key, value] of Object.entries(patch)) {
            if (value) copy.set(key, value);
            else copy.delete(key);
          }
          copy.delete("offset");
          return copy;
        },
        { replace: true },
      ),
    [setParams],
  );
}

/** Time windows offered across the dashboard, each with a bucket the API accepts. */
export const WINDOWS = [
  { value: "1h", label: "1h", hours: 1, bucket: "minute" },
  { value: "24h", label: "24h", hours: 24, bucket: "hour" },
  { value: "7d", label: "7d", hours: 24 * 7, bucket: "hour" },
  { value: "30d", label: "30d", hours: 24 * 30, bucket: "day" },
] as const;

export type WindowKey = (typeof WINDOWS)[number]["value"];

export function windowOf(key: string) {
  return WINDOWS.find((w) => w.value === key) ?? WINDOWS[1];
}
