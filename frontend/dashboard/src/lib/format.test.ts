import { describe, expect, it } from "vitest";

import {
  formatCompact,
  formatMoney,
  formatMinor,
  formatMoneyCompact,
  formatQuantity,
  formatMs,
  formatPercent,
  formatRelative,
  humanize,
  isUuid,
  parseMoney,
  shortId,
  streamIdTime,
} from "@/lib/format";

describe("formatMoney", () => {
  it("matches the backend's format_amount", () => {
    expect(formatMoney(100_000, "KRW")).toBe("₩100,000");
    expect(formatMoney(5_000_000, "KRW")).toBe("₩5,000,000");
    expect(formatMoney(1234, "USD")).toBe("$12.34");
    expect(formatMoney(5, "EUR")).toBe("€0.05");
    expect(formatMoney(0, "USD")).toBe("$0.00");
    expect(formatMoney(500_000, "JPY")).toBe("¥500,000");
  });

  it("signs negative amounts with a true minus, and positive ones on request", () => {
    expect(formatMoney(-22_872_000, "KRW")).toBe("−₩22,872,000");
    expect(formatMoney(100, "USD", { sign: "always" })).toBe("+$1.00");
  });

  it("writes exchange assets to 8 decimals with their code, like format_amount", () => {
    expect(formatMoney(1_000_000, "BTC")).toBe("0.01000000 BTC");
    expect(formatMoney(-65_012_300_000, "USDT")).toBe("−650.12300000 USDT");
    expect(formatMoney(1_000_000_000_000, "USDT")).toBe("10,000.00000000 USDT");
    expect(formatMoney(1, "BTC")).toBe("0.00000001 BTC");
  });

  it("is exact for the largest amount the platform accepts", () => {
    expect(formatMoney(10 ** 15, "USD")).toBe("$10,000,000,000,000.00");
  });
});

describe("formatMinor and formatQuantity", () => {
  it("writes the number alone, exactly", () => {
    expect(formatMinor(150_000_000, "BTC")).toBe("1.50000000");
    expect(formatMinor(-2_500_000_000, "USDT", { sign: "always" })).toBe("−25.00000000");
    expect(formatMinor(100_000, "KRW", { sign: "always" })).toBe("+100,000");
  });

  it("groups decimal strings without turning them into floats", () => {
    expect(formatQuantity("10000.5")).toBe("10,000.5");
    expect(formatQuantity("-0.25")).toBe("−0.25");
    expect(formatQuantity("0.123456789012345678")).toBe("0.123456789012345678");
    expect(formatQuantity("1234567")).toBe("1,234,567");
  });
});

describe("formatMoneyCompact", () => {
  it("keeps significant digits for assets and abbreviates currencies", () => {
    expect(formatMoneyCompact(100_999_000, "BTC")).toBe("1.00999 BTC");
    expect(formatMoneyCompact(1_000_000_000_000, "USDT")).toBe("10K USDT");
    expect(formatMoneyCompact(-22_900_000, "KRW")).toBe("−₩22.9M");
  });
});

describe("parseMoney", () => {
  it("parses what an operator types into exact minor units", () => {
    expect(parseMoney("100000", "KRW")).toBe(100_000);
    expect(parseMoney("1,000,000", "KRW")).toBe(1_000_000);
    expect(parseMoney("₩ 5,000,000", "KRW")).toBe(5_000_000);
    expect(parseMoney("12.34", "USD")).toBe(1234);
    expect(parseMoney("12.5", "USD")).toBe(1250);
    expect(parseMoney("0.1", "EUR")).toBe(10);
  });

  it("rejects what the currency cannot hold", () => {
    expect(parseMoney("12.5", "KRW")).toBeNull(); // won has no minor unit
    expect(parseMoney("1.234", "USD")).toBeNull();
    expect(parseMoney("0", "KRW")).toBeNull();
    expect(parseMoney("-5", "KRW")).toBeNull();
    expect(parseMoney("1e6", "KRW")).toBeNull();
    expect(parseMoney("", "KRW")).toBeNull();
    expect(parseMoney("1000000000000001", "KRW")).toBeNull();
  });

  it("never goes through a float", () => {
    // 0.29 * 100 === 28.999999999999996 in floating point.
    expect(parseMoney("0.29", "USD")).toBe(29);
    expect(parseMoney("1.10", "USD")).toBe(110);
  });
});

describe("compact numbers", () => {
  it("stays exact below 10,000 and compacts above", () => {
    expect(formatCompact(1284)).toBe("1,284");
    expect(formatCompact(12_900)).toBe("12.9K");
    expect(formatCompact(4_200_000)).toBe("4.2M");
    expect(formatMoneyCompact(22_872_000, "KRW")).toBe("₩22.9M");
    expect(formatMoneyCompact(420_000, "USD")).toBe("$4,200");
  });
});

describe("durations, ratios and times", () => {
  it("formats latency for humans", () => {
    expect(formatMs(0.42)).toBe("0.4 ms");
    expect(formatMs(21.4)).toBe("21 ms");
    expect(formatMs(1250)).toBe("1.25 s");
    expect(formatMs(null)).toBe("—");
  });

  it("formats ratios", () => {
    expect(formatPercent(0.9876)).toBe("98.8%");
    expect(formatPercent(null)).toBe("—");
  });

  it("says how long ago", () => {
    const now = Date.parse("2026-12-05T12:00:00Z");
    expect(formatRelative("2026-12-05T11:59:58Z", now)).toBe("just now");
    expect(formatRelative("2026-12-05T11:59:18Z", now)).toBe("42 s ago");
    expect(formatRelative("2026-12-05T11:55:00Z", now)).toBe("5 min ago");
    expect(formatRelative("2026-12-03T12:00:00Z", now)).toBe("2 d ago");
  });

  it("reads the time out of a stream entry ID", () => {
    expect(streamIdTime("1796461435925-0").toISOString()).toBe("2026-12-05T09:03:55.925Z");
  });
});

describe("identifiers and codes", () => {
  it("recognises UUIDs and shortens them", () => {
    const id = "793aaf3a-2c3b-4da5-b767-12aac1aaf74d";
    expect(isUuid(id)).toBe(true);
    expect(isUuid(" 793aaf3a-2c3b-4da5-b767-12aac1aaf74d ")).toBe(true);
    expect(isUuid("793aaf3a")).toBe(false);
    expect(shortId(id)).toBe("793aaf3a");
  });

  it("humanizes enum codes", () => {
    expect(humanize("INSUFFICIENT_FUNDS")).toBe("Insufficient funds");
    expect(humanize("payment.created")).toBe("Payment created");
  });
});
