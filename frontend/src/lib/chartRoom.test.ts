// What ECharts itself draws, read back from its drawing: every name is there, whole, in
// sight and clear of the others, in tiles of many sizes.
import { BarChart, LineChart, PieChart } from "echarts/charts";
import { GridComponent, LegendComponent, TooltipComponent } from "echarts/components";
import * as echarts from "echarts/core";
import { LabelLayout } from "echarts/features";
import { SVGRenderer } from "echarts/renderers";
import { describe, expect, it } from "vitest";
import { type ChartResult, cartesianOption, pieOption } from "./chartOptions";
import { cut, placeNames, placeSlices, type Room, textWidth, withWholeLegend } from "./chartRoom";
import type { Item, ItemData } from "./dashboard";
import type { ResultColumn } from "./semantic";
import { resolveTheme } from "./theme";

echarts.use([BarChart, LineChart, PieChart, GridComponent, LegendComponent, TooltipComponent, LabelLayout, SVGRenderer]);
// It measures text as the rules do.
echarts.setPlatformAPI({ measureText: (text, font) => ({ width: textWidth(text, Number(/([\d.]+)px/.exec(font ?? "")?.[1] ?? 12)) }) });

const calendar = { timezone: "Australia/Melbourne", weekStart: "monday" as const, fiscalYearStartMonth: 7, fiscalYearLabel: "fy_end_year" as const };
const theme = resolveTheme(undefined, false);
const columns: ResultColumn[] = [
  { name: "g.fund", label: "Fund", type: "string", role: "dimension", format: null, grain: null },
  { name: "g.total", label: "Total", type: "float", role: "measure", format: null, grain: null },
];
const SLOTS: Record<string, Record<string, string[]>> = {
  combo: { category: ["g.fund"], bars: ["g.total"] },
  line: { x: ["g.fund"], y: ["g.total"] },
  area: { x: ["g.fund"], y: ["g.total"] },
};
const inputOf = (visual: string, rows: unknown[][], config = {}, selected?: unknown[][]) => ({
  data: { itemId: "v", columns, rows, rowCount: rows.length, truncated: false, rlsBypassed: false, ...(selected ? { highlight: { rows: selected, truncated: false } } : {}) } as ItemData,
  item: { id: "v", visual, position: { x: 0, y: 0, w: 6, h: 6 }, bindings: SLOTS[visual] ?? { category: ["g.fund"], value: ["g.total"] } } as Item,
  config, theme, calendar,
});

interface Drawn {
  text: string;
  box: { x: number; y: number; width: number; height: number };
}

/** Every text in the chart, and where it is. A text at a slant has the box of its middle. */
function textsIn(result: ChartResult, room: Room, printed = false): Drawn[] {
  const chart = echarts.init(null, null, { renderer: "svg", ssr: true, ...room });
  const option = result.fit?.(room) ?? result.option;
  chart.setOption({ ...(printed ? withWholeLegend(option, room) : option), animation: false });
  const found = chart.getZr().storage.getDisplayList(true).flatMap((element): Drawn[] => {
    const text = (element as unknown as { style: { text?: string } }).style.text;
    if (element.type !== "tspan" || !text) return [];
    const box = element.getBoundingRect().clone();
    const [a, b] = element.transform ?? [1, 0];
    if (element.transform) box.applyTransform(element.transform);
    if (Math.abs(b!) < 0.01 * Math.abs(a!)) return [{ text, box }];
    return [{ text, box: { x: box.x + box.width / 2 - 5, y: box.y + box.height / 2 - 5, width: 10, height: 10 } }];
  });
  chart.dispose();
  return found;
}

const sizes: Room[] = [200, 250, 316, 358, 390, 460, 560, 700, 1100].flatMap((width) => [170, 236, 290, 380, 560, 700].map((height) => ({ width, height })));
const touching = (texts: Drawn[]) =>
  texts.flatMap(({ text, box: a }, i) =>
    texts
      .slice(i + 1)
      .filter(({ box: b }) => Math.min(a.x + a.width, b.x + b.width) - Math.max(a.x, b.x) > 1 && Math.min(a.y + a.height, b.y + b.height) - Math.max(a.y, b.y) > 1)
      .map((other) => `${text} and ${other.text}`),
  );
const outside = (texts: Drawn[], { width, height }: Room) =>
  texts.filter(({ box }) => box.x < -1 || box.y < -1 || box.x + box.width > width + 1 || box.y + box.height > height + 1).map(({ text }) => text);

const channels = [["Online", 41.06], ["Direct mail", 22.44], ["Phone", 16.56], ["Event", 10.18], ["Workplace giving", 6.55], ["Bequest", 3.21]];
const states = [["New South Wales", 30], ["Victoria", 27], ["Queensland", 20], ["Western Australia", 9], ["South Australia", 7], ["Australian Capital Territory", 5], ["Tasmania", 1.5], ["Northern Territory", 0.5]];

describe("the names of a pie's slices", () => {
  const pies: [string, unknown[][], object, unknown[][]?][] = [
    ["six channels", channels, {}],
    // A selection splits the slices, and the name goes with the larger part.
    ["six channels with a selection", channels, {}, [["Online", 2], ["Direct mail", 21], ["Phone", 8], ["Workplace giving", 6.55]]],
    ["eight states with a selection", states, { maxSlices: 8 }, states.map(([name, value], i) => [name, ((value as number) * (i + 1)) / 9])],
    ["eight states", states, { maxSlices: 8, donut: false }],
    ["two halves", [["Yes", 50], ["No", 50]], {}],
    ["one slice", [["(blank)", 7]], {}],
    ["one large and five tiny", [["Everything else", 95], ["a", 1], ["bb", 1], ["ccc", 1], ["dddd", 1], ["eeeee", 1]], {}],
  ];
  it.each(pies)("are all there, with their shares: %s", (_, rows, config, selected) => {
    const result = pieOption(inputOf("pie", rows, config, selected));
    const total = rows.reduce((sum, [, value]) => sum + (value as number), 0);
    for (const room of sizes) {
      const at = `${room.width} x ${room.height}`;
      const texts = textsIn(result, room);
      const written = texts.map(({ text }) => text);
      const shares = written.filter((text) => text.endsWith("%"));
      expect(shares.reduce((sum, text) => sum + parseFloat(text), 0), `the shares at ${at}`).toBeCloseTo(100, 1);
      expect(shares, at).toHaveLength(rows.length);
      for (const [name, value] of rows) {
        // In a list, a name may be longer than its column: then its beginning is there.
        const whole = written.includes(String(name));
        const begun = written.some((text) => text.endsWith("...") && text.length >= 7 && String(name).startsWith(text.slice(0, -3)));
        expect(whole || begun, `${String(name)} (${((100 * (value as number)) / total).toFixed(1)}%) at ${at}: ${written.join(" | ")}`).toBe(true);
      }
      expect(touching(texts), at).toEqual([]);
      expect(outside(texts, room), at).toEqual([]);
    }
  });

  it("stay beside the slices as long as they fit, and are whole on a phone", () => {
    const texts = channels.map(([name, value]) => ({ name: String(name), share: `${value}%`, part: (value as number) / 100 }));
    expect(placeSlices({ width: 700, height: 290 }, texts)).toBeNull();
    for (const phone of [{ width: 316, height: 236 }, { width: 358, height: 640 }]) {
      const list = placeSlices(phone, texts)!;
      expect(list.name).toBeGreaterThanOrEqual(textWidth("Workplace giving", 12));
      expect(list.radius).toBeGreaterThan(55);
    }
    // Full screen, the list is below the pie, and easy to tap.
    const full = placeSlices({ width: 358, height: 640 }, texts)!;
    expect(full.top).toBeGreaterThan(full.center[1] + full.radius);
    expect(full.row).toBeGreaterThan(24);
  });

  it("have one row for a slice that highlights a selection, and may have braces", () => {
    const rows = [["Library {new}", 60], ["Scholarships and prizes", 40]];
    const result = pieOption(inputOf("pie", rows, {}, [["Library {new}", 10], ["Scholarships and prizes", 40]]));
    const written = textsIn(result, { width: 316, height: 236 }).map(({ text }) => text);
    expect(written).toEqual(["Library {new\uff5d", "60%", "Scholarships and prizes", "40%"]);
  });

  it("are drawn anew only when something moves", () => {
    const { fit } = pieOption(inputOf("pie", channels));
    expect(fit!({ width: 700, height: 290 })).toBe(fit!({ width: 720, height: 290 }));
    expect(fit!({ width: 316, height: 236 })).not.toBe(fit!({ width: 300, height: 236 }));
  });
});

describe("the names under bars", () => {
  const funds = [["Scholarships", 745_000], ["Medical Research", 744_000], ["Student Hardship", 741_000], ["Library", 740_000], ["Sport", 739_000], ["Where most needed", 738_000]];
  const schools = Array.from({ length: 16 }, (_, i) => [`${["North", "South", "East", "West"][i % 4]}${["ern", "side", "gate", "field"][i >> 2]}`, 100 - i]);
  it.each([["bar", funds], ["combo", funds], ["bar", states], ["bar", schools], ["line", funds], ["area", states]] as [("bar" | "combo" | "line" | "area"), unknown[][]][])("are all there: %s", (kind, rows) => {
    const result = cartesianOption(kind, inputOf(kind, rows));
    for (const room of sizes) {
      if ((room.width - 68) / rows.length < 14) continue; // no room for a name to each
      const at = `${room.width} x ${room.height}`;
      const texts = textsIn(result, room);
      const names = texts.filter(({ text }) => /[a-z]{3}/i.test(text));
      for (const [name] of rows) {
        const words = String(name).split(" ");
        const there = names.some(({ text }) => String(name).startsWith(text.replace(/\.\.\.$/, "")) && (text.length > 4 || text === words[0]));
        expect(there, `${String(name)} at ${at}: ${names.map(({ text }) => text).join(" | ")}`).toBe(true);
      }
      expect(touching(names), at).toEqual([]);
      expect(outside(names, room), at).toEqual([]);
    }
  });

  it("are in one line or two where there is room, and turned on a phone", () => {
    const names = funds.map(([name]) => String(name));
    expect(placeNames({ width: 1100, height: 290 }, names, 1)).toMatchObject({ lines: names, turn: 0 });
    expect(placeNames({ width: 560, height: 290 }, names, 1)).toMatchObject({ lines: expect.arrayContaining(["Medical\nResearch", "Library"]) });
    expect(placeNames({ width: 316, height: 236 }, names, 1)).toMatchObject({ lines: [expect.stringMatching(/^Schol/), ...names.slice(1, 5), expect.stringMatching(/^Where most/)], turn: 40 });
    expect(placeNames({ width: 316, height: 236 }, schools.map(([name]) => String(name)), 1)).toMatchObject({ lines: schools.map(([name]) => name), turn: 90 });
  });

  it("are left to ECharts when they are too many, when the chart is low, and for periods", () => {
    expect(placeNames({ width: 316, height: 236 }, Array.from({ length: 80 }, (_, i) => `Segment ${i}`), 1)).toBeNull();
    expect(placeNames({ width: 316, height: 90 }, funds.map(([name]) => String(name)), 1)).toBeNull();
    expect(placeNames({ width: 316, height: 90 }, ["Library", "Sport"], 1)).toEqual({ lines: ["Library", "Sport"], turn: 0 });
    const periods = { ...inputOf("bar", [["2026-07-01", 5]]) };
    periods.data = { ...periods.data, columns: [{ ...columns[0]!, role: "time", grain: "month" }, columns[1]!] };
    expect(cartesianOption("bar", periods).fit).toBeUndefined();
    expect(cartesianOption("bar", inputOf("bar", funds, { orientation: "horizontal" })).fit).toBeUndefined();
  });
});

describe("a value of a line that has no neighbour", () => {
  const split: ResultColumn[] = [
    { name: "g.month", label: "Month", type: "string", role: "dimension", format: null, grain: null },
    { name: "g.who", label: "Who", type: "string", role: "dimension", format: null, grain: null },
    { name: "g.total", label: "Total", type: "float", role: "measure", format: null, grain: null },
  ];
  // "Both" has a gap in February, so its first value stands alone as well.
  const rows = [["Jan", "Alone", 5], ["Jan", "Both", 2], ["Feb", "Pair", 3], ["Mar", "Pair", 4], ["Mar", "Both", 7], ["Apr", "Both", 8]];
  const lines = (visual: "line" | "area", of: unknown[][], config = {}) =>
    cartesianOption(visual, {
      data: { itemId: "v", columns: split, rows: of, rowCount: of.length, truncated: false, rlsBypassed: false } as ItemData,
      item: { id: "v", visual, position: { x: 0, y: 0, w: 6, h: 6 }, bindings: { x: ["g.month"], y: ["g.total"], series: ["g.who"] } } as Item,
      config, theme, calendar,
    });
  /** The values, by category and height, at which a dot can be seen. */
  function dotsIn(result: ChartResult, at: [category: number, height: number][], pointedAt?: { seriesIndex: number; dataIndex: number }): typeof at {
    const chart = echarts.init(null, null, { renderer: "svg", ssr: true, width: 460, height: 290 });
    chart.setOption({ ...result.option, animation: false });
    if (pointedAt) chart.dispatchAction({ type: "highlight", ...pointedAt });
    chart.getZr().animation.update(); // a frame, in which it shows what is highlighted
    const seen = chart.getZr().storage.getDisplayList(true).flatMap((element) => {
      const { shape, style, transform } = element as unknown as { shape?: { symbolType?: string }; style: { opacity?: number }; transform?: number[] };
      return shape?.symbolType === "circle" && style.opacity !== 0 && transform ? [[transform[4]!, transform[5]!] as const] : [];
    });
    const places = at.map((place) => ({ place, pixel: chart.convertToPixel({ gridIndex: 0 }, place) as number[] }));
    chart.dispose();
    const found = seen.map(([x, y]) => places.find(({ pixel }) => Math.hypot(pixel[0]! - x, pixel[1]! - y) < 1.5)?.place ?? [x, y]);
    return found.sort(([a, b], [c, d]) => a! - c! || b! - d!) as typeof at;
  }
  const all: [number, number][] = [[0, 2], [0, 5], [1, 3], [2, 4], [2, 7], [3, 8]];

  it("has a dot, and the others have none until they are pointed at", () => {
    const chart = lines("line", rows);
    expect(dotsIn(chart, all)).toEqual([[0, 2], [0, 5]]);
    expect(dotsIn(chart, all, { seriesIndex: 1, dataIndex: 2 })).toContainEqual([2, 7]); // "Both", in March
    expect(dotsIn(lines("line", rows.filter(([, who]) => who === "Pair")), all)).toEqual([]);
    expect(dotsIn(lines("line", rows, { showMarkers: true }), all)).toEqual(all);
  });

  it("has it on top of what it is stacked on", () => {
    expect(dotsIn(lines("area", rows, { stacked: true }), [[0, 2], [0, 5], [0, 7]])).toEqual([[0, 5], [0, 7]]);
  });

  it("has it among so many periods that few are named", () => {
    const many = Array.from({ length: 90 }, (_, i) => [`${2019 + Math.floor(i / 12)}-${(i % 12) + 1}`, "Steady", 5]);
    many.splice(38, 0, [many[37]![0]!, "Alone", 9]);
    for (const config of [{}, { showMarkers: true }]) expect(dotsIn(lines("line", many, config), [[37, 9]])).toContainEqual([37, 9]);
  });
});

describe("the legend of a chart that is printed", () => {
  const split = { ...inputOf("bar", states.slice(0, 3).flatMap(([state], i) => channels.map(([channel, value]) => [state, channel, (value as number) + i]))) };
  split.data = { ...split.data, columns: [columns[0]!, { ...columns[0]!, name: "g.channel", label: "Channel" }, columns[1]!] };
  split.item = { ...split.item, bindings: { category: ["g.fund"], series: ["g.channel"], value: ["g.total"] } };
  const result = cartesianOption("bar", split);
  const paged = (texts: Drawn[]) => texts.some(({ text }) => /^\d\/\d$/.test(text)); // "1/3", between the arrows

  it("has every name, clear of the others and of the chart, where a screen would have arrows", () => {
    const names = channels.map(([name]) => String(name));
    for (const room of sizes.filter(({ height }) => height > 200)) {
      const at = `${room.width} x ${room.height}`;
      const texts = textsIn(result, room, true);
      const legend = texts.filter(({ text }) => names.includes(text));
      expect(legend.map(({ text }) => text).sort(), at).toEqual([...names].sort());
      expect(paged(texts), at).toBe(false);
      expect(touching(texts.filter(({ text }) => names.includes(text) || /^\d+$/.test(text))), at).toEqual([]);
      expect(outside(legend, room), at).toEqual([]);
    }
    expect(paged(textsIn(result, { width: 316, height: 290 }))).toBe(true);
  });

  it("changes nothing of a chart that has none", () => {
    const { option } = cartesianOption("bar", inputOf("bar", states));
    expect(withWholeLegend(option, { width: 300, height: 200 })).toBe(option);
  });
});

describe("a text that is too long", () => {
  it("keeps its beginning", () => {
    expect(cut("Scholarships", 12, 500)).toBe("Scholarships");
    expect(cut("Scholarships\nand prizes", 12, 500)).toBe("Scholarships and prizes");
    expect(cut("Australian Capital Territory", 12, 100)).toMatch(/^Australian.*\.\.\.$/);
    expect(textWidth(cut("Australian Capital Territory", 12, 100), 12)).toBeLessThanOrEqual(100);
  });
});
