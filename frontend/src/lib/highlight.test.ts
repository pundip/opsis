import { describe, expect, it } from "vitest";
import { cartesianOption, pieOption } from "./chartOptions";
import type { Item, ItemData } from "./dashboard";
import { FADED, partsOf, withSelected } from "./highlight";
import type { ResultColumn } from "./semantic";
import { resolveTheme } from "./theme";

const calendar = { timezone: "Australia/Melbourne", weekStart: "monday" as const, fiscalYearStartMonth: 7, fiscalYearLabel: "fy_end_year" as const };
const theme = resolveTheme(undefined, false);
const column = (name: string, role: ResultColumn["role"], extra: Partial<ResultColumn> = {}): ResultColumn => ({
  name, label: name.split(".")[1]!, type: role === "measure" ? "float" : "string", role, format: null, grain: null, ...extra,
});
const data = (columns: ResultColumn[], rows: unknown[][], selected?: unknown[][]): ItemData => ({
  itemId: "v", columns, rows, rowCount: rows.length, truncated: false, rlsBypassed: false,
  ...(selected ? { highlight: { rows: selected, truncated: false } } : {}),
});
const item = (visual: string, bindings: Item["bindings"]): Item => ({
  id: "v", visual, position: { x: 0, y: 0, w: 6, h: 6 }, bindings,
});
type Datum = number | null | { value: number | null; itemStyle: { borderRadius: number } };
type Bar = { name: string; data: Datum[]; stack?: string; label?: object; itemStyle: { color: string; opacity?: number } };
type Mark = { marker: string; seriesIndex: number; dataIndex: number };
type Built = { series: Bar[]; tooltip: { formatter?: (marks: Mark[] | Mark) => string } };
const plain = (data: Datum[]) => data.map((value) => (typeof value === "object" && value !== null ? value.value : value));

describe("the parts of a mark", () => {
  it("add up to the whole, or are drawn apart when they cannot", () => {
    expect(partsOf(100, 30)).toEqual([30, 70]);
    expect(partsOf(-100, -30)).toEqual([-30, -70]);
    expect(partsOf(100, 100)).toEqual([100, 0]);
    expect(partsOf(50, 80)).toEqual([80, 0]); // an average, higher in the selected part
    expect(partsOf(100, -20)).toEqual([-20, 100]);
    expect(partsOf(100, null)).toEqual([null, 100]);
    expect(partsOf(100, 0)).toEqual([0, 100]);
    expect(partsOf(null, 5)).toEqual([5, null]);
  });
});

describe("a bar chart that highlights", () => {
  const columns = [column("g.fund", "dimension"), column("g.total", "measure", { format: "currency_aud" }), column("g.count", "measure")];
  const rows = [["Library", 30, 3], ["<Sport>", 10, 1], [null, 5, 2]];
  const selected = [[null, 5, 1], ["Library", 12, 1], ["Gone", 99, 9]];
  const build = (config: Record<string, unknown> = {}, value = ["g.total", "g.count"]) =>
    cartesianOption("bar", { data: data(columns, rows, selected), item: item("bar", { category: ["g.fund"], value }), config, theme, calendar });

  it("draws the selected part of each bar, and the rest faded", () => {
    const result = build({ showLabels: true });
    const { series } = result.option as unknown as Built;
    expect(series.map((s) => [s.name, plain(s.data), s.stack])).toEqual([
      ["total", [12, null, 5], "series 0"],
      ["total", [18, 10, 0], "series 0"],
      ["count", [1, null, 1], "series 1"],
      ["count", [2, 1, 1], "series 1"],
    ]);
    expect(series.map((s) => [s.itemStyle.color, s.itemStyle.opacity])).toEqual([
      [theme.palette[0], undefined], [theme.palette[0], FADED], [theme.palette[1], undefined], [theme.palette[1], FADED],
    ]);
    expect(series.every((s) => s.label === undefined)).toBe(true); // two labels on a bar would not add up
    // The far end stays rounded where the whole bar is selected.
    expect(series[0]!.data).toEqual([{ value: 12, itemStyle: { borderRadius: 0 } }, { value: null, itemStyle: { borderRadius: 0 } }, 5]);
    expect(result.categories).toEqual(["Library", "<Sport>", null]);
    expect((build({ stacked: true }).option as unknown as Built).series.every((s) => s.stack === "total")).toBe(true);
  });

  it("says both parts in the tooltip, as text", () => {
    const { tooltip } = build().option as unknown as Built;
    const marks = (dataIndex: number): Mark[] => [0, 1, 2, 3].map((seriesIndex) => ({ marker: "*", seriesIndex, dataIndex }));
    expect(tooltip.formatter!(marks(0))).toBe("Library<br/>*total: <b>$12.00</b> selected of $30.00<br/>*count: <b>1</b> selected of 3");
    expect(tooltip.formatter!(marks(1))).toBe("&lt;Sport&gt;<br/>*total: <b>none</b> selected of $10.00<br/>*count: <b>none</b> selected of 1");
  });

  it("matches the series of a split too, those folded into Other together", () => {
    const split = [column("g.fund", "dimension"), column("g.region", "dimension"), column("g.total", "measure")];
    const many = Array.from({ length: 10 }, (_, i) => ["A", `s${i}`, 100 - i]);
    const part = [["A", "s0", 40], ["A", "s8", 5], ["A", "s9", 6]];
    const result = cartesianOption("bar", { data: data(split, many, part), item: item("bar", { category: ["g.fund"], value: ["g.total"], series: ["g.region"] }), config: {}, theme, calendar });
    const { series } = result.option as unknown as Built;
    expect(series).toHaveLength(16);
    expect(series.slice(0, 2).map((s) => [s.name, plain(s.data)])).toEqual([["s0", [40]], ["s0", [60]]]);
    expect(series.slice(-2).map((s) => [s.name, plain(s.data)])).toEqual([["Other", [11]], ["Other", [93 + 92 + 91 - 11]]]);
  });

  it("is drawn as before when nothing is highlighted", () => {
    const result = cartesianOption("bar", { data: data(columns, rows), item: item("bar", { category: ["g.fund"], value: ["g.total"] }), config: {}, theme, calendar });
    const { series, tooltip } = result.option as unknown as Built;
    expect(series).toHaveLength(1);
    expect(series[0]!.stack).toBeUndefined();
    expect(tooltip.formatter).toBeUndefined();
  });
});

describe("a pie that highlights", () => {
  const columns = [column("g.fund", "dimension"), column("g.total", "measure")];
  type Slice = { name: string; value: number; itemStyle: { opacity?: number }; label?: { show: boolean } };
  const build = (selected?: unknown[][]) => {
    const rows = [["a", 50], ["b", 30], ["c", 15], ["d", 5]];
    const result = pieOption({ data: data(columns, rows, selected), item: item("pie", { category: ["g.fund"], value: ["g.total"] }), config: { maxSlices: 3 }, theme, calendar });
    const option = result.option as unknown as Built & { series: { data: Slice[]; label: { formatter: unknown } }[] };
    return { ...result, slices: option.series[0]!.data as Slice[], label: option.series[0]!.label.formatter, tip: option.tooltip.formatter };
  };

  it("splits each slice, with one label on its larger part", () => {
    const { slices, categories, label, tip } = build([["a", 10], ["c", 15], ["d", 1]]);
    expect(slices.map((s) => [s.name, s.value, s.itemStyle.opacity, s.label?.show])).toEqual([
      ["a", 10, undefined, false], ["a", 40, FADED, undefined],
      ["b", 30, FADED, undefined],
      ["Other", 16, undefined, undefined], ["Other", 4, FADED, false],
    ]);
    expect(categories).toEqual(["a", "a", "b", undefined, undefined]);
    expect((label as (mark: object) => string)({ dataIndex: 1 })).toBe("a\n50%");
    expect(tip!({ marker: "*", seriesIndex: 0, dataIndex: 3 })).toBe("*Other: <b>16</b> selected of 20");
    expect(tip!({ marker: "*", seriesIndex: 0, dataIndex: 2 })).toBe("*b: <b>none</b> selected of 30");
  });

  it("never draws more than the slice", () => {
    expect(build([["a", 80], ["b", -5]]).slices.map((s) => [s.name, s.value])).toEqual([["a", 50], ["b", 30], ["Other", 20]]);
    expect(build().slices.map((s) => [s.name, s.value, s.itemStyle.opacity])).toEqual([["a", 50, undefined], ["b", 30, undefined], ["Other", 20, undefined]]);
  });

  it("selects values, not periods", () => {
    const periods = [column("g.day", "time", { grain: "month" }), columns[1]!];
    const result = pieOption({ data: data(periods, [["2026-07-01", 5]]), item: item("pie", { category: ["g.day"], value: ["g.total"] }), config: {}, theme, calendar });
    expect([result.selectable, build().selectable]).toEqual([false, true]);
  });
});

describe("the table view of a highlighted chart", () => {
  it("has the selected part of each measure beside it", () => {
    const columns = [column("g.fund", "dimension"), column("g.total", "measure"), column("g.region", "dimension")];
    const found = withSelected(data(columns, [["a", 50, "VIC"], ["a", 30, "NSW"]], [["a", 20, "NSW"]]));
    expect(found.columns.map((c) => [c.name, c.label])).toEqual([
      ["g.fund", "fund"], ["g.total", "total"], ["g.total selected", "total (selected)"], ["g.region", "region"],
    ]);
    expect(found.rows).toEqual([["a", 50, null, "VIC"], ["a", 30, 20, "NSW"]]);
    const whole = data(columns, [["a", 50, "VIC"]]);
    expect(withSelected(whole)).toBe(whole);
  });
});
