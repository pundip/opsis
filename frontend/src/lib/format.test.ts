import { describe, expect, it } from "vitest";
import {
  formatBytes, formatCell, formatDuration, formatMeasure, authorOf, steady, timeAgo, toIdentifier,
} from "./format";

describe("format", () => {
  it("formats sizes", () => {
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(1536)).toBe("1.5 KB");
    expect(formatBytes(50 * 1024 * 1024)).toBe("50 MB");
  });

  it("formats durations", () => {
    expect(formatDuration(0.2)).toBe("under 1 s");
    expect(formatDuration(42)).toBe("42 s");
    expect(formatDuration(125)).toBe("2 min 5 s");
  });

  it("describes elapsed time", () => {
    const now = new Date("2026-11-14T12:00:00Z");
    expect(timeAgo("2026-11-14T11:59:55Z", now)).toBe("just now");
    expect(timeAgo("2026-11-14T11:59:20Z", now)).toBe("40 seconds ago");
    expect(timeAgo("2026-11-14T11:59:00Z", now)).toBe("1 minute ago");
    expect(timeAgo("2026-11-14T09:00:00Z", now)).toBe("3 hours ago");
    expect(timeAgo("2026-11-11T12:00:00Z", now)).toBe("3 days ago");
    expect(timeAgo("2027-01-01T00:00:00Z", now)).toBe("just now");
  });

  it("makes dataset identifiers", () => {
    expect(toIdentifier("My Gifts 2026")).toBe("my_gifts_2026");
    expect(toIdentifier("  --Odd/Name--  ")).toBe("odd_name");
    expect(toIdentifier("2026 gifts")).toBe("t_2026_gifts");
  });

  it("formats measures by their model format", () => {
    expect(formatMeasure(1234.5, "currency_aud")).toBe("$1,234.50");
    expect(formatMeasure(0.256, "percent")).toBe("25.6%");
    expect(formatMeasure(1234.567)).toBe("1,234.57");
    expect(formatMeasure(42, "currency_zzzzz")).toBe("42");
    expect(formatMeasure(null, "currency_aud")).toBe("");
  });

  it("rounds an exact half the same way, whichever way the amounts were added up", () => {
    for (const sum of [15289.04, 15289.04 - 2e-11, 15289.04 + 2e-11]) {
      expect(formatMeasure(sum / 16, "currency_aud")).toBe("$955.57");
      expect(formatMeasure(-sum / 16)).toBe("-955.57");
    }
    expect([0.1255, 0.1255 - 1e-16].map((share) => formatMeasure(share, "percent"))).toEqual(["12.6%", "12.6%"]);
    expect(formatMeasure(955.5649, "currency_aud")).toBe("$955.56");
    // Of a large amount it changes no cent, and of none nothing.
    expect(formatMeasure(12_345_678_901.23, "currency_aud")).toBe("$12,345,678,901.23");
    expect(formatMeasure(987_654_321_098.76)).toBe("987,654,321,098.76");
    expect([0, Infinity, -Infinity].map((value) => steady(value))).toEqual([0, Infinity, -Infinity]);
  });

  it("formats cells", () => {
    expect(formatCell(null)).toBe("");
    expect(formatCell(false)).toBe("false");
    expect(formatCell(10.5)).toBe("10.5");
    expect(formatCell("2026-01-05T10:00:00", "timestamp")).toBe("2026-01-05 10:00:00");
  });
});

describe("authorOf", () => {
  it("names the person a change by the assistant was for", () => {
    expect(authorOf({ authorType: "agent", authorName: "Ann Lee" })).toBe("Assistant for Ann Lee");
    expect(authorOf({ authorType: "agent", authorName: "Assistant" })).toBe("Assistant");
    expect(authorOf({ authorType: "user", authorName: "Ann Lee" })).toBe("Ann Lee");
  });
});
