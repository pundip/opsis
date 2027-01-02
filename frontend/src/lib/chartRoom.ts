// What of a chart depends on the room it has: whether its names fit beside their marks, and
// where they go when they do not. ECharts cuts what does not fit, or leaves it out, and in a
// tile as narrow as a phone that was the name of the largest slice (ADR-043).
import type { EChartsCoreOption } from "echarts/core";

export interface Room {
  width: number;
  height: number;
}

export const FONT = "ui-sans-serif, system-ui, 'Segoe UI', sans-serif";

let pen: CanvasRenderingContext2D | null | undefined;

/** How wide a text is, in pixels. */
export function textWidth(text: string, size: number): number {
  pen ??= typeof document === "undefined" ? null : document.createElement("canvas").getContext("2d");
  if (!pen) return text.length * size * 0.56; // nothing to draw on, as in a unit test
  pen.font = `${size}px ${FONT}`;
  return pen.measureText(text).width;
}

/** The text in one line, or as much of it as is no wider than that. */
export function cut(whole: string, size: number, most: number): string {
  const text = whole.replace(/\s+/g, " ");
  if (textWidth(text, size) <= most) return text;
  let end = text.length - 1;
  while (end > 1 && textWidth(`${text.slice(0, end).trimEnd()}...`, size) > most) end--;
  return `${text.slice(0, end).trimEnd()}...`;
}

/** A chart's option for the room there is. It is the same object as long as nothing that
 * depends on the room has changed, so a chart knows when it has to be drawn again. */
export function fitted<Plan>(plan: (room: Room) => Plan, build: (plan: Plan) => EChartsCoreOption): (room: Room) => EChartsCoreOption {
  let last: { key: string; option: EChartsCoreOption } | undefined;
  return (room) => {
    const now = plan(room);
    const key = JSON.stringify(now);
    if (last?.key !== key) last = { key, option: build(now) };
    return last.option;
  };
}

// ---- The legend ----

/** The size of its names, and what stands before one and after it. */
const LEGEND = { font: 12, before: 15, after: 8, padding: 5 };
const LEGEND_LINE = 20;

/** A chart with its whole legend, on as many lines as that takes. On a screen it has one
 * line, and arrows to the rest of it. */
export function withWholeLegend(option: EChartsCoreOption, { width }: Room): EChartsCoreOption {
  const { legend, grid, series } = option as { legend?: object; grid?: { top: number }; series?: { name: string }[] };
  if (!legend || !grid || !series) return option;
  let lines = 1;
  let end = 0;
  for (const name of new Set(series.map((one) => one.name))) {
    const wide = LEGEND.before + textWidth(name, LEGEND.font) + 1;
    if (end > 0 && end + wide > width - 2 * LEGEND.padding) [lines, end] = [lines + 1, 0];
    end += wide + LEGEND.after;
  }
  const whole = { ...legend, type: "plain", itemGap: LEGEND.after, padding: LEGEND.padding };
  return { ...option, legend: whole, grid: { ...grid, top: grid.top + (lines - 1) * LEGEND_LINE } };
}

// ---- The slices of a pie ----

/** The size of their names, and the height of a line of them. */
export const SLICE_FONT = 12;
export const SLICE_LINE = 14;
/** The two parts of the line from a slice to its name, which ECharts draws like this. */
export const LABEL_LINE = { length: 15, length2: 30 };
/** How far a pie reaches, as a share of half the shorter side. */
export const PIE_RADIUS = 0.7;
/** In a list: the mark with the colour of the slice, and the room between the columns. */
export const MARK = 10;
export const MARK_GAP = 6;
export const SHARE_GAP = 10;

export interface SliceText {
  name: string;
  share: string;
  /** Its part of the whole, 0 to 1. */
  part: number;
}

/** The names and shares of a pie as a list, beside it or below. */
export interface SliceList {
  center: [x: number, y: number];
  radius: number;
  left: number;
  top: number;
  /** The height of a row. */
  row: number;
  /** The widths of the two columns. */
  name: number;
  share: number;
}

/** Whether each name has room beside its slice, where ECharts writes it. */
function besideSlices({ width, height }: Room, slices: SliceText[]): boolean {
  const reach = (PIE_RADIUS * Math.min(width, height)) / 2 + LABEL_LINE.length;
  const tall = 2 * SLICE_LINE + 2;
  const sides: [{ y: number; out: number; wide: number }[], { y: number; out: number; wide: number }[]] = [[], []];
  let before = 0;
  for (const { name, share, part } of slices) {
    const angle = 2 * Math.PI * (before + part / 2); // from the top, clockwise
    before += part;
    sides[Math.sin(angle) < 0 ? 0 : 1].push({
      y: height * 0.52 - Math.cos(angle) * reach,
      out: Math.abs(Math.sin(angle)),
      wide: Math.max(textWidth(name, SLICE_FONT), textWidth(share, SLICE_FONT)),
    });
  }
  return sides.every((side) => {
    side.sort((a, b) => a.y - b.y);
    if (side.length * tall > height) return false;
    // Names that would touch are moved apart, and then may be as far out as the widest place.
    const crowded = side.some(({ y }, i) => y < tall / 2 || y > height - tall / 2 || (i > 0 && y - side[i - 1]!.y < tall));
    // After the line come a gap of 5 pixels, the text and a margin.
    const ends = LABEL_LINE.length2 + 5 + (Math.min(width, height) > 200 ? 10 : 2);
    return side.every(({ out, wide }) => wide <= width / 2 - reach * (crowded ? 1 : out) - ends);
  });
}

/** Where the names of a pie's slices go: null is beside the slices, as long as all of them
 * fit there, and a list otherwise. The list stands beside the pie or below it: where the
 * names are whole, and where that leaves the larger pie. */
export function placeSlices(room: Room, slices: SliceText[]): SliceList | null {
  const { width, height } = room;
  if (slices.length === 0 || width < 80 || height < 60 || besideSlices(room, slices)) return null;
  const names = Math.ceil(Math.max(...slices.map(({ name }) => textWidth(name, SLICE_FONT)))) + 1;
  const share = Math.ceil(Math.max(...slices.map((slice) => textWidth(slice.share, SLICE_FONT)))) + 1;
  const rest = MARK + MARK_GAP + SHARE_GAP + share;
  const gap = 16;
  const edge = 6; // a slice under the pointer grows a little

  const limit = (value: number, least: number, most: number) => Math.min(Math.max(value, least), most);
  // The names come first, until the pie would be too small to read.
  const free = width - 2 * edge - gap;
  const aside = { row: limit(height / slices.length, SLICE_LINE, 26), across: Math.min(height - 2 * edge, Math.max(free - rest - names, free * 0.3)), name: 0 };
  aside.name = limit(free - rest - aside.across, 0, names);
  const below = { row: limit((height * 0.45) / slices.length, SLICE_LINE + 2, 30), across: 0, name: limit(width - 2 * edge - rest, 0, names) };
  below.across = Math.min(width - 2 * edge, height - 2 * edge - gap - below.row * slices.length);

  const whole = [aside.name === names, below.name === names];
  if (below.across >= 44 && (whole[0] === whole[1] ? below.across > aside.across : whole[1])) {
    const { name } = below;
    const top = (height - (below.across + gap + below.row * slices.length)) / 2;
    return {
      center: [width / 2, top + below.across / 2],
      radius: below.across / 2,
      left: (width - rest - name) / 2,
      top: top + below.across + gap,
      row: below.row,
      name,
      share,
    };
  }
  const { name } = aside;
  const side = (width - (aside.across + gap + rest + name)) / 2;
  return {
    center: [side + aside.across / 2, height / 2],
    radius: aside.across / 2,
    left: side + aside.across + gap,
    top: (height - aside.row * slices.length) / 2,
    row: aside.row,
    name,
    share,
  };
}

// ---- The names under bars ----

export const NAME_FONT = 11;
/** How many pixels each bar has to have for a name that is turned so far, in degrees. */
const TURNS = [
  { turn: 40, least: 21 },
  { turn: 90, least: 14 },
];
/** A turned name is no longer than this. */
const LONGEST = 120;
/** What the numbers of a value axis take, at most. */
const VALUES = 44;
/** What the margins of the chart take. */
const MARGINS = 24;

/** How the names under a chart are written: each in a line or two no wider than its place,
 * or turned so far, in degrees, and cut to the room it has then. */
export interface Names {
  lines: string[];
  turn: number;
}

/** In two lines at most, or null when a word is too wide for that. */
function inTwoLines(name: string, most: number): string | null {
  const lines: string[] = [];
  for (const word of name.split(/\s+/)) {
    const longer = lines.length > 0 ? `${lines.at(-1)} ${word}` : word;
    if (lines.length > 0 && textWidth(longer, NAME_FONT) <= most) lines[lines.length - 1] = longer;
    else if (textWidth(word, NAME_FONT) <= most) lines.push(word);
    else return null;
  }
  return lines.length <= 2 ? lines.join("\n") : null;
}

/** So that every name is there. Null when there are too many for that: then ECharts writes
 * those that fit. `axes` is how many value axes stand beside them. */
export function placeNames({ width, height }: Room, names: string[], axes: number): Names | null {
  const band = (width - MARGINS - VALUES * axes) / names.length;
  const turn = TURNS.find(({ least }) => band >= least)?.turn;
  if (names.length === 0 || turn === undefined) return null;
  const free = band - 8;
  const inOneLine = { lines: names.map((name) => cut(name, NAME_FONT, free)), turn: 0 };
  if (names.every((name) => textWidth(name, NAME_FONT) <= free)) return inOneLine;
  if (height < 120) return null; // more than a line would leave too little for the bars
  const lines = names.map((name) => inTwoLines(name, free));
  if (lines.every((name) => name !== null)) return { lines, turn: 0 };
  if (free >= LONGEST) return inOneLine;
  const angle = (turn * Math.PI) / 180;
  // A third of the chart is enough for them. The first ones reach to its left edge.
  const most = Math.min(LONGEST, (height * 0.34) / Math.sin(angle));
  const room = (at: number) => (MARGINS / 3 + VALUES + band * (at + 0.5)) / Math.cos(angle) - NAME_FONT;
  return { lines: names.map((name, at) => cut(name, NAME_FONT, Math.min(most, room(at)))), turn };
}
