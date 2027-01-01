// What is selected in a slicer, and the words for it (ADR-041). The server reads a
// selection by the same rules (backend/opsis/dashboards/slicers.py). Pure functions,
// tested in slicers.test.ts.
import { periodLabel } from "./calendar";
import type { AppConfig } from "./config";
import { type DateMode, type Item, type Spec, type ViewState, bindingField, bindingGrain } from "./dashboard";
import { isSlicer, reactionOf, selectionKey, withinReach } from "./interactions";
import { type Grain, RELATIVE_RANGES } from "./semantic";

type Calendar = AppConfig["calendar"];
/** A value of a slicer's field: null is the blank one, and a period is its first day. */
export type Value = string | number | boolean | null;
/** A value of each level, from the top one. Every slicer but a hierarchy has one level. */
export type Path = Value[];

export interface Level {
  field: string;
  grain?: Grain;
}

export const levelsOf = (slicer: Item): Level[] =>
  (slicer.bindings?.field ?? []).map((binding) => ({ field: bindingField(binding), grain: bindingGrain(binding) }));

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);
const isValue = (value: unknown): value is Value =>
  value === null || typeof value === "string" || typeof value === "number" || typeof value === "boolean";

// ---- the selection in the view state -----------------------------------------------

/** What a slicer starts with. The slicers of a sync group share one. */
export function defaultOf(spec: Spec, slicer: Item): unknown {
  const key = selectionKey(slicer);
  return spec.items.find((item) => isSlicer(item) && selectionKey(item) === key && (item.slicer?.default ?? null) !== null)?.slicer
    ?.default;
}

/** What is selected in a slicer: what the viewer chose, or else what it starts with. */
export function selectedIn(spec: Spec, state: ViewState, slicer: Item): unknown {
  const key = selectionKey(slicer);
  return Object.hasOwn(state.slicers, key) ? state.slicers[key] : defaultOf(spec, slicer);
}

/** The view state after selecting something in a slicer. Null clears it, which has to be
 * remembered when the slicer starts with something. */
export function withSelection(spec: Spec, state: ViewState, slicer: Item, selected: unknown): ViewState {
  const slicers = { ...state.slicers };
  delete slicers[selectionKey(slicer)];
  if ((selected ?? null) !== null) slicers[selectionKey(slicer)] = selected;
  else if (defaultOf(spec, slicer) !== undefined) slicers[selectionKey(slicer)] = null;
  return { ...state, slicers };
}

// ---- lists, dropdowns, tiles and hierarchies -----------------------------------------

/** The values ticked: these, or after Select all, every value `except` these. */
export interface Ticked {
  paths: Path[];
  except: boolean;
}

export type Tick = "on" | "part" | "off";
export const NOTHING: Ticked = { paths: [], except: false };
export const EVERYTHING: Ticked = { paths: [], except: true };

export function readTicked(slicer: Item, selected: unknown): Ticked {
  if (selected === "all") return EVERYTHING;
  const except = isRecord(selected) && Array.isArray(selected.except);
  const listed = except ? (selected as { except: unknown[] }).except : selected;
  if (!Array.isArray(listed)) return NOTHING;
  const most = levelsOf(slicer).length;
  const paths =
    slicer.slicer?.type === "hierarchy"
      ? listed.filter((path): path is Path => Array.isArray(path) && path.length > 0 && path.length <= most && path.every(isValue))
      : listed.filter(isValue).map((value) => [value]);
  return { paths, except };
}

/** As the view state and a default keep it. Null when nothing is ticked. */
export function writeTicked(slicer: Item, { paths, except }: Ticked): unknown {
  if (paths.length === 0) return except ? "all" : null;
  const listed = slicer.slicer?.type === "hierarchy" ? paths : paths.map(([value]) => value);
  return except ? { except: listed } : listed;
}

/** Whether a path is another one, or below it. */
export const within = (path: Path, above: Path): boolean =>
  path.length >= above.length && above.every((value, depth) => value === path[depth]);

export function tickOf({ paths, except }: Ticked, path: Path): Tick {
  if (paths.some((listed) => within(path, listed))) return except ? "off" : "on";
  if (paths.some((listed) => within(listed, path))) return "part";
  return except ? "on" : "off";
}

/** The places in a hierarchy whose values all have to be known to toggle a path: when a
 * value above it is listed whole, the others below that are listed instead of it. */
export function splitAt({ paths }: Ticked, path: Path): Path[] {
  const above = paths.find((listed) => listed.length < path.length && within(path, listed));
  return above ? path.slice(above.length).map((_, n) => path.slice(0, above.length + n)) : [];
}

/** After a click on a value: a ticked one is unticked, and any other is ticked whole.
 * `valuesAt` gives every value of a level, below a path ([] is the top one), or null when
 * they are not all known. The answer is null when one of `splitAt` is not. */
export function toggle(ticked: Ticked, path: Path, valuesAt: (above: Path) => readonly Value[] | null): Ticked | null {
  const { paths, except } = ticked;
  const apart = paths.filter((listed) => !within(listed, path));
  if (!paths.some((listed) => within(path, listed))) {
    const next = { except, paths: [...apart, path] };
    // Every value unticked one by one is nothing selected, however it began.
    return except && valuesAt([])?.every((value) => tickOf(next, [value]) === "off") ? NOTHING : next;
  }
  const rest: Path[] = [];
  for (const parent of splitAt(ticked, path)) {
    const values = valuesAt(parent);
    if (values === null) return null;
    for (const value of values) if (value !== path[parent.length]) rest.push([...parent, value]);
  }
  return { except, paths: [...apart.filter((listed) => !within(path, listed)), ...rest] };
}

/** After a click in a slicer that selects one value at a time. */
export function pick(ticked: Ticked, path: Path): Ticked {
  return !ticked.except && ticked.paths.length === 1 && tickOf(ticked, path) === "on" && ticked.paths[0]!.length === path.length
    ? NOTHING
    : { paths: [path], except: false };
}

/** The values ticked at a level (below `above`) that it does not offer now: the other
 * filters leave nothing with them, or they are past the end of a long list. */
export function missingFrom({ paths, except }: Ticked, above: Path, offered: readonly Value[]): Value[] {
  if (except) return [];
  const here = paths.filter((path) => path.length > above.length && within(path, above)).map((path) => path[above.length]!);
  return [...new Set(here)].filter((value) => !offered.includes(value));
}

export function valueLabel(value: Value, grain: Grain | undefined, calendar: Calendar): string {
  if (value === null) return "(blank)";
  if (value === "") return "(empty text)";
  return grain ? periodLabel(String(value), grain, calendar) : String(value);
}

export const matches = (label: string, search: string): boolean => label.toLowerCase().includes(search.trim().toLowerCase());

function tickedLabel({ paths, except }: Ticked, levels: Level[], calendar: Calendar): string {
  if (paths.length === 0) return "All";
  const names = paths.map((path) => valueLabel(path.at(-1)!, levels[path.length - 1]?.grain, calendar));
  if (except) return names.length <= 2 ? `All but ${names.join(" and ")}` : `All but ${names.length}`;
  return names.length <= 2 ? names.join(", ") : `${names.length} selected`;
}

// ---- between two numbers ----------------------------------------------------------------

export interface Between {
  min?: number;
  max?: number;
}

const finite = (value: unknown) => (typeof value === "number" && Number.isFinite(value) ? value : undefined);

export function readBetween(selected: unknown): Between {
  if (!isRecord(selected)) return {};
  const [min, max] = [finite(selected.min), finite(selected.max)];
  if (min !== undefined && max !== undefined && min > max) return {};
  return { ...(min === undefined ? {} : { min }), ...(max === undefined ? {} : { max }) };
}

const plain = (value: number) => new Intl.NumberFormat("en-AU", { maximumFractionDigits: 6 }).format(value);

// ---- dates ---------------------------------------------------------------------------------

export interface Dates {
  from?: string;
  to?: string;
  relative?: string;
}

/** Whether this is a day as the server takes it: YYYY-MM-DD, and in the calendar. */
export function isDay(value: unknown): value is string {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const time = Date.parse(`${value}T00:00:00Z`);
  return !Number.isNaN(time) && new Date(time).toISOString().slice(0, 10) === value && !value.startsWith("0000");
}

export const RELATIVE_UNITS: [string, string][] = [
  ["day", "days"],
  ["week", "weeks"],
  ["month", "months"],
  ["fiscal_quarter", "financial quarters"],
  ["fiscal_year", "financial years"],
  ["quarter", "calendar quarters"],
  ["year", "calendar years"],
];
const PERIODS: Record<string, string> = Object.fromEntries(RELATIVE_UNITS.slice(1).map(([unit, plural]) => [unit, plural.slice(0, -1)]));
const UNIT_PATTERN = Object.keys(PERIODS).join("|");
const RELATIVE = new RegExp(
  `^(?:(today|yesterday|all_time)|(this|last)_(${UNIT_PATTERN})|last_([1-9]\\d{0,3})_(day|${UNIT_PATTERN})s|(${UNIT_PATTERN})_to_date)$`,
);

/** "last_7_days" as its number and unit; undefined for any other range. */
export function lastN(name: string | undefined): { count: number; unit: string } | undefined {
  const found = RELATIVE.exec(name ?? "");
  return found?.[4] ? { count: Number(found[4]), unit: found[5]! } : undefined;
}

const capital = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

export function relativeLabel(name: string): string {
  const known = RELATIVE_RANGES.find(([key]) => key === name)?.[1];
  const found = RELATIVE.exec(name);
  if (known || !found) return known ?? name;
  const [, fixed, which, unit, count, units, toDate] = found;
  if (fixed) return fixed === "all_time" ? "All dates" : capital(fixed);
  if (which) return `${capital(which)} ${PERIODS[unit!]}`;
  if (toDate) return `${capital(PERIODS[toDate]!)} to date`;
  // The last one of something is the current one, up to today.
  if (count === "1") return units === "day" ? "Today" : `${capital(PERIODS[units!]!)} to date`;
  return `Last ${count} ${RELATIVE_UNITS.find(([key]) => key === units)![1]}`;
}

/** What a date slicer offers in relative mode, besides the last N days and so on. */
export const RELATIVE_CHOICES = [
  "today", "yesterday", "this_week", "last_week", "this_month", "last_month",
  "this_fiscal_quarter", "last_fiscal_quarter", "fiscal_quarter_to_date",
  "this_fiscal_year", "last_fiscal_year", "fiscal_year_to_date",
  "this_quarter", "last_quarter", "this_year", "last_year", "year_to_date",
]; // prettier-ignore

export const modeOf = (slicer: Item): DateMode => slicer.slicer?.dateMode ?? "between";

/** The dates a date slicer filters by: only what its mode shows, as the server does. */
export function readDates(slicer: Item, selected: unknown): Dates {
  if (!isRecord(selected)) return {};
  const mode = modeOf(slicer);
  if (mode === "relative") {
    const name = selected.relative;
    return typeof name === "string" && RELATIVE.test(name) && name !== "all_time" ? { relative: name } : {};
  }
  const from = mode !== "before" && isDay(selected.from) ? { from: selected.from } : {};
  const to = mode !== "after" && isDay(selected.to) ? { to: selected.to } : {};
  const range: Dates = { ...from, ...to };
  return range.from && range.to && range.from > range.to ? {} : range;
}

/** A selection as what a slicer starts with: only what the slicer would show of it.
 * Undefined when that is nothing, and for Select all, which filters nothing either. */
export function asDefault(slicer: Item, selected: unknown): unknown {
  const type = slicer.slicer?.type;
  if (type === "between" || type === "date") {
    const ends = type === "date" ? readDates(slicer, selected) : readBetween(selected);
    return Object.keys(ends).length > 0 ? ends : undefined;
  }
  const ticked = readTicked(slicer, selected);
  const several = ticked.except || ticked.paths.length > 1;
  return ticked.paths.length === 0 || (several && slicer.slicer?.multi === false) ? undefined : writeTicked(slicer, ticked);
}

// ---- in words ----------------------------------------------------------------------------

/** A range of days, either end of which may be open. Null when both are. */
export function daysLabel(from: string | undefined, to: string | undefined, calendar: Calendar): string | null {
  const day = (value: string) => periodLabel(value, "day", calendar);
  if (from && to) return from === to ? day(from) : `${day(from)} to ${day(to)}`;
  return from ? `From ${day(from)}` : to ? `Up to ${day(to)}` : null;
}

/** What is selected in a slicer, in a few words. Null when nothing is. */
export function selectionLabel(slicer: Item, selected: unknown, calendar: Calendar): string | null {
  const type = slicer.slicer?.type;
  if (type === "between") {
    const { min, max } = readBetween(selected);
    if (min !== undefined && max !== undefined) return `${plain(min)} to ${plain(max)}`;
    return min !== undefined ? `${plain(min)} or more` : max !== undefined ? `${plain(max)} or less` : null;
  }
  if (type === "date") {
    const { from, to, relative } = readDates(slicer, selected);
    return relative ? relativeLabel(relative) : daysLabel(from, to, calendar);
  }
  const ticked = readTicked(slicer, selected);
  return ticked.paths.length === 0 && !ticked.except ? null : tickedLabel(ticked, levelsOf(slicer), calendar);
}

/** A field's label where the server has not said it: as it makes one itself. */
export const fieldName = (field: string): string => capital(field.split(".")[1]?.replace(/_/g, " ") ?? field);

/** What to call a slicer with no title before the server has said its field's label. */
export const slicerName = (slicer: Item, label?: string | null): string => {
  const [level] = levelsOf(slicer);
  return slicer.title || label || (level ? fieldName(level.field) : "Slicer");
};

/** The slicers that filter something on a page and are not on it, one for each selection:
 * those of other pages, and on a phone those it leaves out. Their selections are shown
 * above the page: nothing on it is filtered unseen. */
export function slicersElsewhere(spec: Spec, page: string | undefined, phone = false): Item[] {
  const here = spec.items.filter((item) => item.page === page && !(phone && item.phone?.hidden));
  const shown = new Set(here.filter(isSlicer).map(selectionKey));
  const found = new Map<string, Item>();
  for (const slicer of spec.items.filter(isSlicer)) {
    const key = selectionKey(slicer);
    if (shown.has(key) || found.has(key)) continue;
    const reaches = (item: Item) => item.visual !== "text" && withinReach(slicer, item) && reactionOf(spec, slicer.id, item.id) !== "none";
    if (here.some(reaches)) found.set(key, slicer);
  }
  return [...found.values()];
}

// ---- the range slider's positions -------------------------------------------------------

/** A slider's stops, 0 to `stops`: the ends are the lowest and highest values exactly,
 * and those between them are round. */
export interface Scale<T> {
  stops: number;
  valueAt: (stop: number) => T;
  stopOf: (value: T) => number;
}

const between = (value: number, low: number, high: number) => Math.min(high, Math.max(low, value));

/** Null when there is nothing to slide between. */
export function numberScale(min: unknown, max: unknown): Scale<number> | null {
  const [low, high] = [finite(min), finite(max)];
  if (low === undefined || high === undefined || low >= high) return null;
  const raw = (high - low) / 100;
  const size = 10 ** Math.floor(Math.log10(raw));
  const nice = [1, 2, 5, 10].find((n) => n * size >= raw * 0.999)! * size;
  // Whole numbers stay whole, but from 0 to 1 is more likely a share than a flag.
  const whole = Number.isInteger(low) && Number.isInteger(high) && high - low > 1;
  const step = whole ? Math.max(1, nice) : nice;
  const first = Math.floor(low / step + 1e-9);
  const stops = Math.ceil(high / step - 1e-9) - first;
  return {
    stops,
    valueAt: (stop) => (stop <= 0 ? low : stop >= stops ? high : Number(((first + stop) * step).toPrecision(12))),
    stopOf: (value) => (value <= low ? 0 : value >= high ? stops : between(Math.round(value / step) - first, 0, stops)),
  };
}

const DAY = 86_400_000;
const dayNumber = (day: string) => Math.round(Date.parse(`${day}T00:00:00Z`) / DAY);

export function dayScale(min: unknown, max: unknown): Scale<string> | null {
  if (!isDay(min) || !isDay(max) || min >= max) return null;
  const first = dayNumber(min);
  const stops = dayNumber(max) - first;
  return {
    stops,
    valueAt: (stop) => new Date((first + between(stop, 0, stops)) * DAY).toISOString().slice(0, 10),
    stopOf: (value) => between(dayNumber(value) - first, 0, stops),
  };
}
