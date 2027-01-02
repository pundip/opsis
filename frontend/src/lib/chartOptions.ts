// Pure functions that turn an item's query result into ECharts options.
//
// Mark rules followed here: bars at most 24px thick with a rounded data end,
// 2px lines, light area washes, hairline solid gridlines, one value axis (never
// two), a legend whenever there are two or more series, colours taken from the
// palette in order with the overflow folded into "Other", and text in ink
// colours, never in the series colour. In a bar or pie chart that highlights a
// selection, the rest of each mark is faded (lib/highlight.ts).
import type { EChartsCoreOption } from "echarts/core";
import { periodLabel } from "./calendar";
import {
  cut, fitted, FONT, LABEL_LINE, MARK, MARK_GAP, type Names, PIE_RADIUS, placeNames, placeSlices, type Room,
  SHARE_GAP, SLICE_FONT, SLICE_LINE, type SliceList,
} from "./chartRoom";
import type { AppConfig } from "./config";
import { type Item, type ItemData, bindingAxis, bindingField, bound } from "./dashboard";
import { formatMeasure, steady } from "./format";
import { FADED, partsOf } from "./highlight";
import type { ResultColumn } from "./semantic";
import { type ChartTheme, seriesColor } from "./theme";

type Calendar = AppConfig["calendar"];
type Config = Record<string, unknown>;

export interface ChartInput {
  data: ItemData;
  item: Item;
  config: Config;
  theme: ChartTheme;
  calendar: Calendar;
}

export interface ChartResult {
  option: EChartsCoreOption;
  /** The same for the room there is, where the names in the chart depend on it. */
  fit?: (room: Room) => EChartsCoreOption;
  /** For click handling: the field on the category axis and its raw values, in axis order. */
  categoryField?: string;
  categories?: unknown[];
  selectable?: boolean;
}

export const OTHER = "Other";
const BLANK = "(blank)";

export function displayValue(value: unknown, column: ResultColumn | undefined, calendar: Calendar): string {
  if (value === null || value === undefined || value === "") return BLANK;
  if (column?.role === "time" && column.grain) return periodLabel(String(value), column.grain, calendar);
  if (column?.type === "timestamp") return String(value).replace("T", " ");
  return String(value);
}

export function compactNumber(value: number): string {
  return new Intl.NumberFormat("en-AU", { notation: "compact", maximumFractionDigits: 1 }).format(steady(value));
}

function escapeHtml(text: string): string {
  return text.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);
}

const number = (value: unknown) => (typeof value === "number" && Number.isFinite(value) ? value : null);

/** "300 of 1,000": what a tooltip says of a mark that highlights a selection. */
function selectedOf(selected: number | null, whole: number | null, column: ResultColumn): string {
  const part = selected === null ? "none" : formatMeasure(selected, column.format);
  return `<b>${escapeHtml(part)}</b> selected of ${escapeHtml(formatMeasure(whole, column.format))}`;
}

function chrome(theme: ChartTheme) {
  const axisLabel = { color: theme.muted, fontSize: 11 };
  return {
    text: { fontFamily: FONT },
    tooltip: {
      backgroundColor: theme.surface,
      borderColor: theme.grid,
      borderWidth: 1,
      textStyle: { color: theme.ink, fontSize: 12 },
      confine: true,
      className: "opsis-tip",
    },
    legend: {
      type: "scroll" as const,
      top: 0,
      left: 0,
      icon: "roundRect",
      itemWidth: 10,
      itemHeight: 10,
      textStyle: { color: theme.inkSecondary, fontSize: 12 },
      pageTextStyle: { color: theme.muted },
    },
    categoryAxis: {
      type: "category" as const,
      axisLine: { lineStyle: { color: theme.axis } },
      axisTick: { show: false },
      axisLabel: { ...axisLabel, hideOverlap: true, width: 110, overflow: "truncate" as const },
    },
    valueAxis: {
      type: "value" as const,
      axisLine: { show: false },
      axisTick: { show: false },
      splitLine: { lineStyle: { color: theme.grid, width: 1, type: "solid" as const } },
      axisLabel: { ...axisLabel, formatter: (v: number) => (Math.abs(v) >= 10_000 ? compactNumber(v) : String(v)) },
    },
  };
}

interface SeriesData {
  name: string;
  values: (number | null)[];
  column: ResultColumn;
  kind: "bar" | "line";
  color: string;
  /** Drawn against the right-hand value axis (combo chart only). */
  right?: boolean;
  /** The part of each value that is selected in another visual or a slicer. */
  selected?: (number | null)[];
}

/** A value of a line whose dot is only seen when it is pointed at. */
const UNMARKED = { itemStyle: { opacity: 0 }, emphasis: { itemStyle: { opacity: 1 } } };

/** Bar, line, area and combo charts: one category axis and one value axis.
 * A combo chart gets a second, right-hand value axis when a measure asks for it. */
export function cartesianOption(kind: "bar" | "line" | "area" | "combo", input: ChartInput): ChartResult {
  const { data, item, config, theme, calendar } = input;
  const index = (ref: string | undefined) => (ref ? data.columns.findIndex((c) => c.name === ref) : -1);
  const categoryRef = bound(item, kind === "bar" || kind === "combo" ? "category" : "x")[0];
  const seriesRef = kind === "combo" ? undefined : bound(item, "series")[0];
  const comboRole = (role: "bars" | "lines", mark: "bar" | "line") =>
    (item.bindings?.[role] ?? []).map((entry) => ({ ref: bindingField(entry), kind: mark, right: bindingAxis(entry) === "right" }));
  const measures: { ref: string; kind: "bar" | "line"; right?: boolean }[] =
    kind === "combo"
      ? [...comboRole("bars", "bar"), ...comboRole("lines", "line")]
      : bound(item, kind === "bar" ? "value" : "y").map((ref) => ({ ref, kind: kind === "bar" ? ("bar" as const) : ("line" as const) }));
  const ci = index(categoryRef);
  const usable = measures.filter((m) => index(m.ref) >= 0);
  if (ci < 0 || usable.length === 0) return { option: {} };
  const categoryColumn = data.columns[ci]!;

  // Categories in the order the query returned them.
  const categories: unknown[] = [];
  const position = new Map<string, number>();
  for (const row of data.rows) {
    const key = JSON.stringify(row[ci]);
    if (!position.has(key)) {
      position.set(key, categories.length);
      categories.push(row[ci]);
    }
  }

  const series: SeriesData[] = [];
  /** The series a row has values for, and the values. */
  let valuesIn: (row: unknown[]) => [SeriesData | undefined, unknown][];
  const si = index(seriesRef);
  if (si >= 0) {
    // One measure, split by a dimension. Keep the largest groups, fold the rest into Other.
    const measure = usable[0]!;
    const mi = index(measure.ref);
    const totals = new Map<string, number>();
    for (const row of data.rows) {
      const name = displayValue(row[si], data.columns[si], calendar);
      totals.set(name, (totals.get(name) ?? 0) + Math.abs(number(row[mi]) ?? 0));
    }
    const ranked = [...totals.entries()].sort((a, b) => b[1] - a[1]).map(([name]) => name);
    const kept = ranked.length > theme.palette.length ? ranked.slice(0, theme.palette.length - 1) : ranked;
    // Colours follow the name, not the rank, so a filter does not repaint the survivors.
    const names = [...kept].sort((a, b) => a.localeCompare(b));
    const lookup = new Map<string, SeriesData>();
    names.forEach((name, i) => {
      lookup.set(name, { name, values: categories.map(() => null), column: data.columns[mi]!, kind: measure.kind, color: seriesColor(theme, i) });
    });
    if (kept.length < ranked.length) {
      lookup.set(OTHER, { name: OTHER, values: categories.map(() => null), column: data.columns[mi]!, kind: measure.kind, color: theme.other });
    }
    series.push(...lookup.values());
    valuesIn = (row) => [[lookup.get(displayValue(row[si], data.columns[si], calendar)) ?? lookup.get(OTHER), row[mi]]];
  } else {
    usable.forEach((measure, i) => {
      const column = data.columns[index(measure.ref)]!;
      series.push({ name: column.label ?? column.name, values: categories.map(() => null), column, kind: measure.kind, color: seriesColor(theme, i), right: Boolean(measure.right) });
    });
    const places = usable.map((measure) => index(measure.ref));
    valuesIn = (row) => series.map((target, i) => [target, row[places[i]!]]);
  }
  const addUp = (rows: unknown[][], into: "values" | "selected") => {
    for (const row of rows) {
      const at = position.get(JSON.stringify(row[ci]));
      if (at === undefined) continue;
      for (const [target, found] of valuesIn(row)) {
        const value = number(found);
        const totals = target?.[into];
        if (totals && value !== null) totals[at] = (totals[at] ?? 0) + value;
      }
    }
  };
  addUp(data.rows, "values");
  if (data.highlight && kind === "bar") {
    for (const s of series) s.selected = categories.map(() => null);
    addUp(data.highlight.rows, "selected");
  }

  const c = chrome(theme);
  const horizontal = kind === "bar" && config.orientation === "horizontal";
  const stacked = Boolean(config.stacked) && (kind !== "line");
  const showLegend = series.length > 1;
  const showLabels = Boolean(config.showLabels) && categories.length <= 12 && series.length <= 2;
  const labels = categories.map((value) => displayValue(value, categoryColumn, calendar));
  const categoryAxis = { ...c.categoryAxis, data: labels, inverse: horizontal };
  // Two value axes only when a measure asks for the right-hand one and another stays on the left.
  const dual = series.some((s) => s.right) && series.some((s) => !s.right);
  const axisName = (right: boolean) => series.filter((s) => Boolean(s.right) === right).map((s) => s.name).join(", ");
  const namedAxis = (right: boolean) => ({
    ...c.valueAxis,
    name: axisName(right),
    nameLocation: "end" as const,
    nameGap: 10,
    nameTextStyle: { color: theme.inkSecondary, fontSize: 11, align: right ? ("right" as const) : ("left" as const) },
    // One set of grid lines, from the left axis, so the two scales do not tangle.
    splitLine: right ? { show: false } : c.valueAxis.splitLine,
    position: right ? ("right" as const) : ("left" as const),
    alignTicks: right ? true : undefined,
  });
  const legendName = (s: SeriesData) => (dual && s.right ? `${s.name} (right axis)` : s.name);
  // With a selection highlighted, each series is drawn as two (its parts, in that order),
  // and the tooltip says both on one line.
  const aboutParts = (marks: { marker: string; seriesIndex: number; dataIndex: number }[]) => {
    const lines = marks
      .filter((mark) => mark.seriesIndex % 2 === 0)
      .map((mark) => {
        const s = series[mark.seriesIndex / 2]!;
        return `${mark.marker}${escapeHtml(s.name)}: ${selectedOf(s.selected?.[mark.dataIndex] ?? null, s.values[mark.dataIndex] ?? null, s.column)}`;
      });
    return [escapeHtml(labels[marks[0]?.dataIndex ?? 0] ?? ""), ...lines].join("<br/>");
  };
  const option: EChartsCoreOption = {
    textStyle: c.text,
    animationDuration: 250,
    aria: { enabled: true },
    grid: { left: 8, right: dual ? 8 : 16, top: (showLegend ? 34 : 12) + (dual ? 22 : 0), bottom: 4, containLabel: true },
    tooltip: {
      ...c.tooltip,
      trigger: "axis",
      axisPointer: { type: kind === "bar" ? "shadow" : "line", lineStyle: { color: theme.axis } },
      formatter: series.some((s) => s.selected) ? aboutParts : undefined,
    },
    legend: showLegend ? c.legend : undefined,
    xAxis: horizontal ? c.valueAxis : categoryAxis,
    yAxis: horizontal ? categoryAxis : dual ? [namedAxis(false), namedAxis(true)] : c.valueAxis,
    series: series.flatMap((s, i): object[] => {
      const isArea = kind === "area";
      const base = {
        name: legendName(s),
        yAxisIndex: dual && s.right ? 1 : 0,
        data: s.values,
        tooltip: { valueFormatter: (v: unknown) => formatMeasure(v, s.column.format) },
        emphasis: { focus: "series" as const },
      };
      if (s.kind === "bar") {
        const bar = {
          ...base,
          type: "bar",
          stack: stacked ? "total" : undefined,
          barMaxWidth: 24,
          barGap: "10%",
          itemStyle: {
            color: s.color,
            borderRadius: stacked ? 0 : horizontal ? [0, 4, 4, 0] : [4, 4, 0, 0],
            borderColor: theme.surface,
            borderWidth: stacked ? 1 : 0, // the gap between stacked segments
          },
          label: showLabels
            ? { show: true, position: horizontal ? "right" : "top", color: theme.inkSecondary, fontSize: 11, formatter: (p: { value: unknown }) => formatMeasure(p.value, s.column.format) }
            : undefined,
        };
        if (!s.selected) return [bar];
        const parts = s.values.map((whole, at) => partsOf(whole, s.selected![at] ?? null));
        const part = { ...bar, stack: bar.stack ?? `series ${i}`, label: undefined, emphasis: undefined };
        return [
          // Only the far end of a bar is rounded, whichever part that is.
          { ...part, data: parts.map(([value, rest]) => (rest ? { value, itemStyle: { borderRadius: 0 } } : value)) },
          { ...part, data: parts.map(([, rest]) => rest), itemStyle: { ...bar.itemStyle, opacity: FADED } },
        ];
      }
      // A line goes from one value to the next, so one without a neighbour has a dot instead.
      const alone = s.values.map((value, at) => value !== null && (s.values[at - 1] ?? null) === null && (s.values[at + 1] ?? null) === null);
      const dots = alone.includes(true);
      return [{
        ...base,
        data: dots && !config.showMarkers ? s.values.map((value, at) => (value === null || alone[at] ? value : { value, ...UNMARKED })) : s.values,
        type: "line",
        stack: isArea && stacked ? "total" : undefined,
        smooth: Boolean(config.smooth),
        symbol: "circle",
        symbolSize: 8,
        showSymbol: Boolean(config.showMarkers) || dots,
        showAllSymbol: dots ? true : "auto", // also where the name under it has no room
        lineStyle: { width: 2, color: s.color },
        itemStyle: { color: s.color, borderColor: theme.surface, borderWidth: 2 },
        areaStyle: isArea ? { color: s.color, opacity: stacked ? 0.22 : 0.1 } : undefined,
        connectNulls: false,
      }];
    }),
  };
  const underAxis = (names: Names | null): EChartsCoreOption => {
    if (!names) return option;
    // They are cut to their room already, so they have no width of their own.
    const written = { interval: 0, rotate: names.turn, width: undefined, lineHeight: 13, formatter: (_: string, at: number) => names.lines[at] ?? "" };
    return { ...option, xAxis: { ...categoryAxis, axisLabel: { ...categoryAxis.axisLabel, ...written } } };
  };
  return {
    option,
    // Of periods a few are enough, as the others can be told from them.
    fit: horizontal || categoryColumn.role === "time" ? undefined : fitted((room) => placeNames(room, labels, dual ? 2 : 1), underAxis),
    categoryField: categoryRef,
    categories,
    selectable: categoryColumn.role === "dimension",
  };
}

/** Pie and donut: the largest slices, with the rest folded into Other. */
export function pieOption(input: ChartInput): ChartResult {
  const { data, item, config, theme, calendar } = input;
  const categoryRef = bound(item, "category")[0];
  const ci = data.columns.findIndex((c) => c.name === categoryRef);
  const vi = data.columns.findIndex((c) => c.name === bound(item, "value")[0]);
  if (ci < 0 || vi < 0) return { option: {} };
  const column = data.columns[vi]!;
  const max = Math.min(Number(config.maxSlices ?? 6), theme.palette.length);
  const picked = data.highlight && new Map(data.highlight.rows.map((row) => [JSON.stringify(row[ci]), number(row[vi])]));
  const all = data.rows
    .map((row) => ({
      raw: row[ci],
      name: displayValue(row[ci], data.columns[ci], calendar),
      value: number(row[vi]) ?? 0,
      selected: picked?.get(JSON.stringify(row[ci])) ?? null,
    }))
    .filter((slice) => slice.value > 0)
    .sort((a, b) => b.value - a.value);
  const kept = all.length > max ? all.slice(0, max - 1) : all;
  const folded = all.slice(kept.length);
  const order = [...kept].map((s) => s.name).sort((a, b) => a.localeCompare(b));
  const slices = kept.map((slice) => ({ ...slice, color: seriesColor(theme, order.indexOf(slice.name)) }));
  if (folded.length > 0) {
    slices.push({
      raw: undefined,
      // The data can have an "Other" of its own.
      name: kept.some((slice) => slice.name === OTHER) ? "All others" : OTHER,
      value: folded.reduce((sum, slice) => sum + slice.value, 0),
      selected: folded.reduce<number | null>((sum, slice) => (slice.selected === null ? sum : (sum ?? 0) + slice.selected), null),
      color: theme.other,
    });
  }
  const total = slices.reduce((sum, slice) => sum + slice.value, 0);
  const marks = slices.flatMap((slice) => {
    const plain = { slice, value: slice.value, itemStyle: { color: slice.color }, named: true };
    if (!picked) return [plain];
    const selected = Math.min(Math.max(slice.selected ?? 0, 0), slice.value);
    const rest = slice.value - selected;
    return [
      { ...plain, value: selected, named: selected >= rest },
      { ...plain, value: rest, named: rest > selected, itemStyle: { color: slice.color, opacity: FADED } },
    ].filter((mark) => mark.value > 0);
  });
  const c = chrome(theme);
  const shareOf = (value: number) => `${Number(steady((100 * value) / total).toFixed(2))}%`;
  const hole = config.donut === false ? 0 : 0.48 / PIE_RADIUS;
  const percent = (share: number) => `${Math.round(100 * share)}%`;
  const ink = { color: theme.inkSecondary, fontSize: SLICE_FONT };
  const besideSlices = {
    radius: [percent(hole * PIE_RADIUS), percent(PIE_RADIUS)],
    center: ["50%", "52%"],
    label: {
      ...ink,
      opacity: 1, // on a faded part too
      formatter: picked ? ({ dataIndex }: { dataIndex: number }) => `${marks[dataIndex]!.slice.name}\n${shareOf(marks[dataIndex]!.slice.value)}` : "{b}\n{d}%",
    },
    labelLine: { ...LABEL_LINE, lineStyle: { color: theme.axis, opacity: 1 } },
    labelLayout: {},
  };
  // Each row is the label of its slice, moved into a list: it answers to a pointer and a tap.
  const inList = (list: SliceList) => ({
    radius: [hole * list.radius, list.radius],
    center: list.center,
    label: {
      ...ink,
      opacity: 1,
      position: "inside",
      formatter: ({ dataIndex, percent: part }: { dataIndex: number; percent: number }) => {
        const { slice } = marks[dataIndex]!;
        // A closing brace would end the name's column.
        const name = cut(slice.name, SLICE_FONT, list.name).replaceAll("}", "\uff5d");
        return `{mark|}{name|${name}}{share|${picked ? shareOf(slice.value) : `${part}%`}}`;
      },
      backgroundColor: "transparent", // the gaps in a row are part of it
      padding: [(list.row - SLICE_LINE) / 2, 0],
      rich: {
        mark: { width: MARK, height: MARK, borderRadius: 2, backgroundColor: "inherit" },
        name: { ...ink, lineHeight: SLICE_LINE, width: list.name, padding: [0, SHARE_GAP, 0, MARK_GAP] },
        share: { ...ink, lineHeight: SLICE_LINE, width: list.share, align: "right" },
      },
    },
    labelLine: { show: false },
    labelLayout: ({ dataIndex }: { dataIndex: number }) => ({
      x: list.left,
      y: list.top + (slices.indexOf(marks[dataIndex]!.slice) + 0.5) * list.row,
      align: "left",
      verticalAlign: "middle",
    }),
  });
  const build = (list: SliceList | null): EChartsCoreOption => ({
    textStyle: c.text,
    animationDuration: 250,
    aria: { enabled: true },
    tooltip: {
      ...c.tooltip,
      trigger: "item",
      valueFormatter: (v: unknown) => formatMeasure(v, column.format),
      formatter: picked
        ? ({ marker, dataIndex }: { marker: string; dataIndex: number }) => {
            const { slice } = marks[dataIndex]!;
            return `${marker}${escapeHtml(slice.name)}: ${selectedOf(slice.selected, slice.value, column)}`;
          }
        : undefined,
    },
    series: [
      {
        type: "pie",
        ...(list ? inList(list) : besideSlices),
        // The two parts of a slice that highlights a selection have one label between them.
        data: marks.map(({ slice, value, itemStyle, named }) => ({
          name: slice.name,
          value,
          itemStyle,
          ...(named ? {} : { label: { show: false }, labelLine: { show: false } }),
        })),
        itemStyle: { borderColor: theme.surface, borderWidth: 2 },
        emphasis: { scale: true, scaleSize: 4 },
      },
    ],
  });
  const texts = slices.map(({ name, value }) => ({ name, share: shareOf(value), part: value / total }));
  return {
    option: build(null),
    fit: fitted((room) => placeSlices(room, texts), build),
    categoryField: categoryRef,
    categories: marks.map((mark) => mark.slice.raw),
    selectable: data.columns[ci]!.role === "dimension",
  };
}

/** Scatter: one point per item. Colour keeps the three largest groups plus Other. */
export function scatterOption(input: ChartInput): ChartResult {
  const { data, item, config, theme, calendar } = input;
  const find = (role: string) => data.columns.findIndex((c) => c.name === bound(item, role)[0]);
  const [di, xi, yi, si] = [find("detail"), find("x"), find("y"), find("series")];
  if (di < 0 || xi < 0 || yi < 0) return { option: {} };
  const [xColumn, yColumn] = [data.columns[xi]!, data.columns[yi]!];
  const groups = new Map<string, [number, number, string][]>();
  for (const row of data.rows) {
    const x = number(row[xi]);
    const y = number(row[yi]);
    if (x === null || y === null) continue;
    const group = si >= 0 ? displayValue(row[si], data.columns[si], calendar) : (data.columns[di]!.label ?? "Items");
    if (!groups.has(group)) groups.set(group, []);
    groups.get(group)!.push([x, y, displayValue(row[di], data.columns[di], calendar)]);
  }
  // Every pair of colours is compared in a scatter, so only three are safe.
  const ranked = [...groups.entries()].sort((a, b) => b[1].length - a[1].length);
  const kept = ranked.length > 3 ? ranked.slice(0, 3) : ranked;
  const other = ranked.slice(kept.length).flatMap(([, points]) => points);
  const names = kept.map(([name]) => name).sort((a, b) => a.localeCompare(b));
  const size = Number(config.pointSize ?? 8);
  const c = chrome(theme);
  const axis = (column: ResultColumn) => ({
    ...c.valueAxis,
    name: column.label ?? column.name,
    nameLocation: "middle" as const,
    nameGap: 28,
    nameTextStyle: { color: theme.inkSecondary, fontSize: 12 },
    scale: true,
  });
  const make = (name: string, points: [number, number, string][], color: string) => ({
    name,
    type: "scatter",
    data: points,
    symbolSize: size,
    itemStyle: { color, opacity: 0.85, borderColor: theme.surface, borderWidth: 1 },
  });
  const series = kept.map(([name, points]) => make(name, points, seriesColor(theme, names.indexOf(name))));
  if (other.length) series.push(make(OTHER, other, theme.other));
  return {
    option: {
      textStyle: c.text,
      animationDuration: 250,
      aria: { enabled: true },
      grid: { left: 8, right: 16, top: series.length > 1 ? 34 : 12, bottom: 26, containLabel: true },
      legend: series.length > 1 ? c.legend : undefined,
      tooltip: {
        ...c.tooltip,
        trigger: "item",
        formatter: (p: { value: [number, number, string]; seriesName: string }) =>
          `<b>${escapeHtml(p.value[2])}</b><br/>${escapeHtml(xColumn.label ?? "")}: ${escapeHtml(formatMeasure(p.value[0], xColumn.format))}` +
          `<br/>${escapeHtml(yColumn.label ?? "")}: ${escapeHtml(formatMeasure(p.value[1], yColumn.format))}`,
      },
      xAxis: axis(xColumn),
      yAxis: { ...axis(yColumn), nameGap: 44 },
      series,
    },
  };
}
