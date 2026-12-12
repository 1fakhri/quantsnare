import { describe, expect, it } from "vitest";
import { formatP, modelDisplayName, pct, relTime, shortHash, shortKey, thresholdNote, usd, usdCompact, utc } from "./format";

describe("format", () => {
  it("usd: 4 significant digits under $0.01, trailing zeros dropped", () => {
    expect(usd(0.0049)).toBe("$0.0049");
    expect(usd(0.00612875)).toBe("$0.006129");
    expect(usd(0.000123456)).toBe("$0.0001235");
    expect(usd(0.024515)).toBe("$0.0245");
    expect(usd(1.5)).toBe("$1.50");
    expect(usd(0)).toBe("$0");
  });

  it("usdCompact: 2 significant digits under $0.01 (the exact figure sits in the footnote)", () => {
    expect(usdCompact(0.00612875)).toBe("$0.0061");
    expect(usdCompact(0.0049)).toBe("$0.0049");
    expect(usdCompact(0.024515)).toBe("$0.0245");
    expect(usdCompact(0)).toBe("$0");
  });

  it("thresholdNote: names the threshold a 3+ decimal P sits beside; null for ordinary values", () => {
    expect(thresholdNote(0.599, "uncertain")).toBe("< 0.6");
    expect(thresholdNote(0.5998, "uncertain")).toBe("< 0.6");
    expect(thresholdNote(0.3004, "uncertain")).toBe("> 0.3");
    expect(thresholdNote(0.41, "uncertain")).toBeNull();
    expect(thresholdNote(0.6, "flagged")).toBeNull();
  });

  it("formatP: two decimals, more only when rounding would cross a status threshold", () => {
    expect(formatP(0.4084)).toBe("0.41");
    expect(formatP(0.5998)).toBe("0.5998");
    expect(formatP(0.59)).toBe("0.59");
    expect(formatP(0.3004)).toBe("0.3004");
    expect(formatP(0.6)).toBe("0.60");
    // the signed status wins over p (the validator classifies before rounding): when no precision
    // resolves it, show the side of the threshold the signed status is on
    expect(formatP(0.6, "uncertain")).toBe("<0.6000");
    expect(formatP(0.3, "uncertain")).toBe(">0.3000");
  });

  it("pct: whole numbers without decimals, else one decimal", () => {
    expect(pct(90)).toBe("90%");
    expect(pct(86.66666)).toBe("86.7%");
    expect(pct(0)).toBe("0%");
  });

  it("relTime: compact relative time", () => {
    const now = Date.parse("2026-12-11T10:00:00Z");
    expect(relTime("2026-12-11T09:59:40Z", now)).toBe("just now");
    expect(relTime("2026-12-11T09:55:00Z", now)).toBe("5 min ago");
    expect(relTime("2026-12-11T07:00:00Z", now)).toBe("3 h ago");
    expect(relTime("2026-12-08T10:00:00Z", now)).toBe("3 d ago");
    expect(relTime("not-a-date", now)).toBe("—");
    expect(relTime("", now)).toBe("—");
  });

  it("utc, shortKey, shortHash, modelDisplayName", () => {
    expect(utc("2026-12-11T07:18:22Z")).toBe("2026-12-11 07:18 UTC");
    expect(shortKey("5DRtzzejJ2YVSa7D4BGjA56WJBSuG2McrRHyMAPJP2chu5Qm")).toBe("5DRtzz…5Qm");
    expect(shortHash("324f6f20c2ec640596336148cfa107ef621c89fda423cdd941d7b5d9eb3e8797")).toBe("324f6f20…8797");
    expect(modelDisplayName("qwen/qwen3.8-27b")).toBe("Qwen3.8-27B");
    expect(modelDisplayName("qwen/qwen3.8-flash")).toBe("Qwen3.8-flash");
  });
});
