/**
 * Display formatting. Money arrives as an integer in the currency's minor unit
 * (KRW: won, USD: cents) and is never turned into a float for arithmetic: the
 * same rules as shared/schemas/money.py on the backend.
 *
 * The ledger also mirrors exchange assets (BTC, USDT...): any code that is not
 * one of the ISO currencies below has CRYPTO_EXPONENT decimal places and is
 * written with its code after the number: "0.01000000 BTC".
 */
import type { Currency } from "@/lib/types";

export const CURRENCIES: readonly Currency[] = ["KRW", "USD", "EUR", "JPY"];

export const MINOR_UNIT_EXPONENTS: Record<Currency, number> = { KRW: 0, JPY: 0, USD: 2, EUR: 2 };

export const CURRENCY_SYMBOLS: Record<Currency, string> = { KRW: "₩", JPY: "¥", USD: "$", EUR: "€" };

export const MAX_MINOR_AMOUNT = 10 ** 15;

/** Decimal places of every exchange asset: Binance reports amounts to 8 decimals. */
export const CRYPTO_EXPONENT = 8;

export function exponentOf(currency: string): number {
  return MINOR_UNIT_EXPONENTS[currency as Currency] ?? CRYPTO_EXPONENT;
}

/** True for ISO currencies (₩, $...), false for exchange assets (BTC, USDT...). */
export function isFiat(currency: string): boolean {
  return currency in CURRENCY_SYMBOLS;
}

/** Put the number and the unit together: "₩100", "−$1.00", "0.5 BTC". */
function withUnit(sign: string, number: string, currency: string): string {
  const symbol = CURRENCY_SYMBOLS[currency as Currency];
  return symbol ? `${sign}${symbol}${number}` : `${sign}${number} ${currency}`;
}

function groupThousands(digits: string): string {
  return digits.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
}

/**
 * `formatMoney(100000, "KRW") === "₩100,000"`, `formatMoney(1234, "USD") === "$12.34"`,
 * `formatMoney(1_000_000, "BTC") === "0.01000000 BTC"`.
 */
export function formatMoney(
  minor: number,
  currency: string,
  options: { sign?: "auto" | "always" } = {},
): string {
  const [sign, body] = splitMinor(minor, currency, options.sign);
  return withUnit(sign, body, currency);
}

/** The number alone, for a column whose header names the unit: `formatMinor(150000000, "BTC") === "1.50000000"`. */
export function formatMinor(minor: number, currency: string, options: { sign?: "auto" | "always" } = {}): string {
  return splitMinor(minor, currency, options.sign).join("");
}

function splitMinor(minor: number, currency: string, signMode: "auto" | "always" = "auto"): [string, string] {
  const exponent = exponentOf(currency);
  const digits = String(Math.abs(Math.trunc(minor))).padStart(exponent + 1, "0");
  const major = groupThousands(exponent ? digits.slice(0, -exponent) : digits);
  const body = exponent ? `${major}.${digits.slice(-exponent)}` : major;
  const sign = minor < 0 ? "−" : signMode === "always" && minor > 0 ? "+" : "";
  return [sign, body];
}

/**
 * An exact decimal string from the API ("10000.5", "-0.25"), grouped for reading:
 * "10,000.5", "−0.25". Never goes through a float.
 */
export function formatQuantity(value: string): string {
  const negative = value.startsWith("-");
  const [whole = "0", fraction] = value.replace(/^-/, "").split(".");
  return `${negative ? "−" : ""}${groupThousands(whole)}${fraction ? `.${fraction}` : ""}`;
}

const assetFormatter = new Intl.NumberFormat("en-US", { maximumSignificantDigits: 6 });

/**
 * Short money for tiles and axes: ₩22.9M, $4.2K, 1.00999 BTC. Exact amounts
 * belong in tables.
 */
export function formatMoneyCompact(minor: number, currency: string): string {
  const major = minor / 10 ** exponentOf(currency);
  const negative = major < 0 ? "−" : "";
  const magnitude = Math.abs(major);
  const number = isFiat(currency) || magnitude >= 10_000 ? formatCompact(magnitude) : assetFormatter.format(magnitude);
  return withUnit(negative, number, currency);
}

/**
 * Parse what an operator typed ("1,000,000", "12.5") into minor units, exactly.
 * Returns null for anything that is not a positive amount the currency can hold.
 */
export function parseMoney(input: string, currency: string): number | null {
  const exponent = exponentOf(currency);
  const cleaned = input.replace(/[\s,_]/g, "").replace(/^[₩¥$€]/, "");
  const pattern = exponent ? new RegExp(`^(\\d+)(?:\\.(\\d{1,${exponent}}))?$`) : /^(\d+)$/;
  const match = pattern.exec(cleaned);
  if (!match) return null;
  const [, whole = "", fraction = ""] = match;
  const minor = Number(whole + fraction.padEnd(exponent, "0"));
  if (!Number.isSafeInteger(minor) || minor <= 0 || minor > MAX_MINOR_AMOUNT) return null;
  return minor;
}

const compactFormatter = new Intl.NumberFormat("en-US", {
  notation: "compact",
  maximumFractionDigits: 1,
});
const integerFormatter = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });

/** 1,284 / 12.9K / 4.2M */
export function formatCompact(value: number): string {
  return Math.abs(value) < 10_000 ? integerFormatter.format(value) : compactFormatter.format(value);
}

export function formatNumber(value: number, fractionDigits = 0): string {
  return value.toLocaleString("en-US", {
    minimumFractionDigits: fractionDigits,
    maximumFractionDigits: fractionDigits,
  });
}

/** A 0..1 ratio as a percentage: 0.9876 -> "98.8%". */
export function formatPercent(ratio: number | null | undefined, fractionDigits = 1): string {
  if (ratio === null || ratio === undefined || Number.isNaN(ratio)) return "—";
  return `${(ratio * 100).toFixed(fractionDigits)}%`;
}

/** 0.4 ms, 21 ms, 1.25 s */
export function formatMs(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "—";
  if (ms < 1) return `${ms.toFixed(1)} ms`;
  if (ms < 1000) return `${Math.round(ms)} ms`;
  return `${(ms / 1000).toFixed(ms < 10_000 ? 2 : 1)} s`;
}

export function formatScore(score: number): string {
  return score.toFixed(2);
}

const dateTime = new Intl.DateTimeFormat("en-GB", {
  year: "numeric",
  month: "short",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hour12: false,
});
const dayTime = new Intl.DateTimeFormat("en-GB", {
  month: "short",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});
const timeOnly = new Intl.DateTimeFormat("en-GB", {
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hour12: false,
});
const timeWithMs = new Intl.DateTimeFormat("en-GB", {
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  fractionalSecondDigits: 3,
  hour12: false,
});

export function formatDateTime(iso: string | null | undefined): string {
  return iso ? dateTime.format(new Date(iso)) : "—";
}

/** "05 Dec, 09:03": compact enough for a table cell, with the day kept. */
export function formatDayTime(iso: string | null | undefined): string {
  return iso ? dayTime.format(new Date(iso)) : "—";
}

export function formatTime(iso: string | null | undefined, precise = false): string {
  if (!iso) return "—";
  return (precise ? timeWithMs : timeOnly).format(new Date(iso));
}

/** Axis label for a time bucket. */
export function formatBucket(iso: string, bucket: "minute" | "hour" | "day" | "month"): string {
  const date = new Date(iso);
  switch (bucket) {
    case "minute":
    case "hour":
      return date.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", hour12: false });
    case "day":
      return date.toLocaleDateString("en-GB", { day: "2-digit", month: "short" });
    case "month":
      return date.toLocaleDateString("en-GB", { month: "short", year: "2-digit" });
  }
}

/** "just now", "42 s ago", "5 min ago", "3 h ago", "2 d ago" */
export function formatRelative(iso: string | null | undefined, now: number = Date.now()): string {
  if (!iso) return "—";
  const seconds = Math.round((now - new Date(iso).getTime()) / 1000);
  if (seconds < 5) return "just now";
  if (seconds < 60) return `${seconds} s ago`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min ago`;
  if (seconds < 86_400) return `${Math.floor(seconds / 3600)} h ago`;
  return `${Math.floor(seconds / 86_400)} d ago`;
}

/** The first block of a UUID: enough to recognise, with the full ID one click away. */
export function shortId(id: string | null | undefined): string {
  return id ? id.slice(0, 8) : "—";
}

export const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function isUuid(value: string): boolean {
  return UUID_PATTERN.test(value.trim());
}

/** "INSUFFICIENT_FUNDS" -> "Insufficient funds" */
export function humanize(code: string | null | undefined): string {
  if (!code) return "—";
  const words = code.replace(/[._]/g, " ").toLowerCase();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** Time of a Redis stream entry ID ("1796461435925-0"). */
export function streamIdTime(id: string): Date {
  return new Date(Number(id.split("-", 1)[0]));
}
