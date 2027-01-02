// What is chosen in a file, as conditions on its data: what the filter bar, the slicers
// and a click in a visual put on a tile. The same rules as the server's
// (backend/opsis/dashboards/interactions.py and slicers.py), whose answers the tests
// compare these with. What can filter what is worked out on the server, and is in the file.
import { ApiError } from "../../lib/api";
import type { FilterControl, Item, Reaction, Spec, ViewState } from "../../lib/dashboard";
import { type RelevantState, isSlicer, selectionKey } from "../../lib/interactions";
import { type Level, levelsOf } from "../../lib/slicers";
import { type Calendar, FIRST_DAY, LAST_DAY, isRelative, parseDay, periodEnd, periodStart, writeDay } from "./days";

export type FieldType = "string" | "number" | "boolean" | "time";
export type Scalar = string | number | boolean;
export type Range = { relative?: string; from?: string; to?: string };

/** One test of a field, as a semantic query has it. */
export interface Test {
  field: string;
  op: "eq" | "in" | "not_in" | "is_null" | "is_not_null" | "contains" | "between" | "gte" | "lte" | "in_range";
  values?: unknown[];
  range?: Range;
}
/** A test, or groups of them: a row passes `or` when it passes all of any one group. */
export type Condition = Test | { or: Test[][] };

export const testsIn = (condition: Condition): Test[] => ("or" in condition ? condition.or.flat() : [condition]);

const MAX_ALTERNATIVES = 200;
const MAX_EXCEPTIONS = 100;

const isRecord = (value: unknown): value is Record<string, unknown> => typeof value === "object" && value !== null && !Array.isArray(value);
const isNumber = (value: unknown): value is number => typeof value === "number" && Number.isFinite(value);

// ---- the filter bar --------------------------------------------------------------------

export function controlCondition({ field, type }: Pick<FilterControl, "field" | "type">, value: unknown): Test | null {
  if (value === null || value === undefined || value === "" || (Array.isArray(value) && value.length === 0)) return null;
  if (type === "dateRange") {
    const range = chosenDays(value);
    return range && { field, op: "in_range", range };
  }
  if (type === "multiSelect") return { field, op: "in", values: Array.isArray(value) ? value : [value] };
  if (type === "select") return { field, op: "eq", values: [value] };
  return { field, op: "contains", values: [String(value)] };
}

/** An end that is not filled in yet counts as open. */
function chosenDays(value: unknown): Range | null {
  if (!isRecord(value)) return null;
  if (value.relative) return value.relative === "all_time" ? null : { relative: value.relative as string };
  const ends = { ...(value.from ? { from: value.from as string } : {}), ...(value.to ? { to: value.to as string } : {}) };
  return Object.keys(ends).length > 0 ? ends : null;
}

// ---- slicers ---------------------------------------------------------------------------

/** What is selected in each slicer, by what the selection is kept under. */
export function selections(spec: Spec, state: Pick<ViewState, "slicers">): Map<string, unknown> {
  const found = new Map<string, unknown>();
  for (const slicer of spec.items.filter(isSlicer)) {
    const key = selectionKey(slicer);
    if (Object.hasOwn(state.slicers, key)) found.set(key, state.slicers[key]);
    else if ((found.get(key) ?? null) === null) found.set(key, slicer.slicer?.default ?? null);
  }
  return found;
}

/** Whole days from `from` to `to`, both included. */
interface Span {
  from: number;
  to: number;
}
type Periods = [field: string, span: Span][];
/** Rows that match all of it: one of the values listed for each field, and the days. */
interface Match {
  values: [field: string, listed: (Scalar | null)[]][];
  periods: Periods;
}

/** The conditions a selection makes. All of them must hold. None when nothing is selected. */
export function slicerConditions(slicer: Item, selected: unknown, typeOf: (field: string) => FieldType | undefined, calendar: Calendar): Condition[] {
  if (selected === null || selected === undefined) return [];
  const levels = levelsOf(slicer);
  const field = levels[0]!.field;
  const { type, dateMode = "between" } = slicer.slicer!;
  if (type === "between") return between(field, selected);
  if (type === "date") {
    const range = slicerDays(dateMode, selected);
    return range ? [{ field, op: "in_range", range }] : [];
  }
  const besides = isRecord(selected);
  const listed = besides ? selected.except : selected;
  if (!Array.isArray(listed)) return [];
  const paths: unknown[] = type === "hierarchy" ? listed : listed.map((value) => [value]);
  const found = matchesOf(levels, paths, typeOf, calendar);
  return besides ? allBut(found) : anyOf(found);
}

/** The conditions that pass the rows below one place in a hierarchy. */
export const pathConditions = (levels: Level[], path: unknown, typeOf: (field: string) => FieldType | undefined, calendar: Calendar): Condition[] =>
  anyOf(matchesOf(levels, [path], typeOf, calendar));

function between(field: string, selected: unknown): Test[] {
  if (!isRecord(selected)) return [];
  const [low, high] = [selected.min, selected.max];
  if (isNumber(low) && isNumber(high)) return low > high ? [] : [{ field, op: "between", values: [low, high] }];
  if (isNumber(low)) return [{ field, op: "gte", values: [low] }];
  return isNumber(high) ? [{ field, op: "lte", values: [high] }] : [];
}

/** Only what the slicer's mode shows, and only what can be a range. */
function slicerDays(mode: string, selected: unknown): Range | null {
  if (!isRecord(selected)) return null;
  if (mode === "relative") return isRelative(selected.relative) && selected.relative !== "all_time" ? { relative: selected.relative } : null;
  const from = mode !== "before" && parseDay(selected.from) !== null ? (selected.from as string) : undefined;
  const to = mode !== "after" && parseDay(selected.to) !== null ? (selected.to as string) : undefined;
  if (from !== undefined && to !== undefined && from > to) return null;
  return from === undefined && to === undefined ? null : { ...(from === undefined ? {} : { from }), ...(to === undefined ? {} : { to }) };
}

function matchesOf(levels: Level[], paths: unknown[], typeOf: (field: string) => FieldType | undefined, calendar: Calendar): Match[] {
  const types = levels.map((level) => typeOf(level.field));
  const groups = new Map<string, { values: [string, Scalar | null][]; periods: Periods[] }>();
  for (const path of paths) {
    const read = readPath(levels, types, path, calendar);
    if (!read) continue;
    const key = JSON.stringify(read.values);
    const group = groups.get(key) ?? { values: read.values, periods: [] };
    groups.set(key, group);
    group.periods.push(read.periods);
  }
  return valuesTogether([...groups.values()].map(({ values, periods }) => ({ values, periods: daysTogether(periods) })));
}

/** Whether a value can be one of a field of this type. */
function suits(value: unknown, type: FieldType | undefined): value is Scalar | null {
  if (value === null) return true;
  if (type === "number") return isNumber(value);
  return type === "boolean" ? typeof value === "boolean" : typeof value === "string" || typeof value === "number" || typeof value === "boolean";
}

/** A path's values and the days of its periods. Null when it is not a path of this slicer,
 * or no day is in all of its periods. */
function readPath(levels: Level[], types: (FieldType | undefined)[], path: unknown, calendar: Calendar) {
  if (!Array.isArray(path) || path.length < 1 || path.length > levels.length) return null;
  const values: [string, Scalar | null][] = [];
  const periods = new Map<string, Span>();
  for (const [depth, value] of path.entries()) {
    const { field, grain } = levels[depth]!;
    if (!suits(value, types[depth])) return null;
    if (!grain || value === null) {
      if (!values.some(([name, known]) => name === field && known === value)) values.push([field, value]);
      continue;
    }
    const day = parseDay(String(value).slice(0, 10));
    const from = day === null ? null : periodStart(day, grain, calendar);
    const to = from === null ? null : periodEnd(from, grain);
    if (from === null || to === null) return null;
    const known = periods.get(field);
    const both = known ? { from: Math.max(known.from, from), to: Math.min(known.to, to) } : { from, to };
    if (both.from > both.to) return null;
    periods.set(field, both);
  }
  return { values, periods: [...periods] as Periods };
}

/** Periods of one date field that touch or overlap, joined: twelve months in a row are one
 * range. */
function daysTogether(found: Periods[]): Periods[] {
  if (found.some((periods) => periods.length !== 1)) return [...new Map(found.map((periods) => [JSON.stringify(periods), periods])).values()];
  const byField = new Map<string, Span[]>();
  for (const [[field, span]] of found as [[string, Span]][]) byField.set(field, [...(byField.get(field) ?? []), span]);
  return [...byField].flatMap(([field, spans]) => {
    const joined: Span[] = [];
    for (const span of spans.sort((a, b) => a.from - b.from)) {
      const last = joined.at(-1);
      if (last && span.from <= last.to + 1) last.to = Math.max(last.to, span.to);
      else joined.push({ ...span });
    }
    return joined.map((span): Periods => [[field, span]]);
  });
}

/** Paths that differ only in their last value, as one alternative with a list of values. */
function valuesTogether(groups: { values: [string, Scalar | null][]; periods: Periods[] }[]): Match[] {
  const found: Match[] = [];
  const merged = new Map<string, { parents: [string, Scalar | null][]; field: string; periods: Periods; last: (Scalar | null)[] }>();
  for (const { values, periods: several } of groups) {
    for (const periods of several) {
      if (values.length === 0) {
        found.push({ values: [], periods });
        continue;
      }
      const parents = values.slice(0, -1);
      const [field, value] = values.at(-1)!;
      const key = JSON.stringify([parents, field, periods]);
      const entry = merged.get(key) ?? { parents, field, periods, last: [] };
      merged.set(key, entry);
      entry.last.push(value);
    }
  }
  for (const { parents, field, periods, last } of merged.values()) {
    const known = parents.map(([name, value]): Match["values"][number] => [name, [value]]);
    const rest = [...new Set(last.filter((value) => value !== null))];
    if (rest.length > 0) found.push({ values: [...known, [field, rest]], periods });
    if (last.includes(null)) found.push({ values: [...known, [field, [null]]], periods });
  }
  return found;
}

const isBlank = (listed: (Scalar | null)[]) => listed.length === 1 && listed[0] === null;
const inDays = (field: string, range: Range): Test => ({ field, op: "in_range", range });

/** The rows that match any of these. */
function anyOf(found: Match[]): Condition[] {
  const alternatives = found.map(({ values, periods }) => [
    ...values.map(([field, listed]): Test => (isBlank(listed) ? { field, op: "is_null" } : { field, op: "in", values: listed })),
    ...periods.map(([field, { from, to }]) => inDays(field, { from: writeDay(from), to: writeDay(to) })),
  ]);
  if (alternatives.length <= 1) return alternatives[0] ?? [];
  noMoreThan(MAX_ALTERNATIVES, alternatives.length);
  return [{ or: alternatives }];
}

/** The rows that match none of these: for each, the rows that differ from it in some field.
 * A blank differs from any value, and `not_in` alone would drop it. */
function allBut(found: Match[]): Condition[] {
  noMoreThan(MAX_EXCEPTIONS, found.length);
  return found.map(({ values, periods }) => {
    const differs = [
      ...values.flatMap(([field, listed]): Test[] =>
        isBlank(listed)
          ? [{ field, op: "is_not_null" }]
          : [
              { field, op: "not_in", values: listed },
              { field, op: "is_null" },
            ],
      ),
      ...periods.flatMap(([field, { from, to }]): Test[] => [
        ...(from > FIRST_DAY ? [inDays(field, { to: writeDay(from - 1) })] : []),
        ...(to < LAST_DAY ? [inDays(field, { from: writeDay(to + 1) })] : []),
        { field, op: "is_null" },
      ]),
    ];
    return differs.length > 1 ? { or: differs.map((test) => [test]) } : differs[0]!;
  });
}

function noMoreThan(most: number, count: number): void {
  if (count <= most) return;
  throw new ApiError(
    422,
    "too_many_selections",
    `Too many separate values are selected in a slicer (${count} groups of them, and at most ${most} can be used). Select fewer.`,
  );
}

// ---- everything that is chosen, for one tile or slicer -----------------------------------

/** What the file says can filter a part. */
export interface Reach {
  /** Filters of the filter bar, by id. */
  controls?: string[];
  /** By what a slicer's selection is kept under: the slicer, and how the part reacts. */
  slicers?: Record<string, [id: string, how: Reaction]>;
  /** By the visual that is clicked in: how the part reacts, and the fields it can filter by. */
  visuals?: Record<string, [how: Reaction, fields: string[]]>;
}

/** Conditions of one source. */
export interface Chosen {
  conditions: Condition[];
  /** They pick out a part of what is shown, and filter nothing. */
  highlights: boolean;
  /** They are applied to the data in the file already. */
  applied: boolean;
}

/** What is chosen that reaches a part, in the order the server has it. */
export function chosenFor(
  reach: Reach,
  spec: Spec,
  state: RelevantState,
  kept: { controls: string[]; slicers: string[] },
  typeOf: (field: string) => FieldType | undefined,
  calendar: Calendar,
): Chosen[] {
  const found: Chosen[] = [];
  const controls = new Map((spec.filters ?? []).map((control) => [control.id, control]));
  for (const id of reach.controls ?? []) {
    const control = controls.get(id)!;
    const condition = controlCondition(control, Object.hasOwn(state.filters, id) ? state.filters[id] : control.default);
    if (condition) found.push({ conditions: [condition], highlights: false, applied: kept.controls.includes(id) });
  }
  const selected = selections(spec, state);
  const items = new Map(spec.items.map((item) => [item.id, item]));
  for (const [key, [id, how]] of Object.entries(reach.slicers ?? {})) {
    const conditions = slicerConditions(items.get(id)!, selected.get(key), typeOf, calendar);
    const highlights = how === "highlight";
    if (conditions.length > 0) found.push({ conditions, highlights, applied: !highlights && kept.slicers.includes(key) });
  }
  for (const { source, field, values } of state.cross) {
    const [how, fields] = reach.visuals?.[source] ?? ["none", []];
    if (how === "none" || !fields.includes(field) || values.length === 0) continue;
    found.push({ conditions: [{ field, op: "in", values }], highlights: how === "highlight", applied: false });
  }
  return found;
}
