// Answers what a dashboard asks, from what is in an exported file: the rows of its tiles and
// what its slicers offer. The answers have the shape of the API's, and are what it would
// give (backend/opsis/services/dashboards.py). What everything showed when the file was
// made is in it as it was, so the file opens at once: a cube is unpacked when something else
// is chosen.
import { ApiError } from "../../lib/api";
import type { Item, ItemData, Offline, SlicerOffer, SlicerRequest } from "../../lib/dashboard";
import { type RelevantState, isSlicer, relevantState, selectionKey } from "../../lib/interactions";
import type { Grain } from "../../lib/semantic";
import { type Level, type Value as Chosen, levelsOf } from "../../lib/slicers";
import { type Condition, type Chosen as Source, type Test, chosenFor, pathConditions, testsIn } from "./conditions";
import { Cube, type Groups, Values, type When, daysOf } from "./cube";
import { FIRST_DAY, parseDay, writeDay, yearBefore } from "./days";
import { type ExportedFile, type Failed, type Model, type SlicerPart, type TilePart, unpackedJson } from "./file";
import { type Tree, type Value, leavesOf, order, worksOut } from "./formula";

const MAX_HIGHLIGHT_ROWS = 10_000;
const MAX_OPTIONS = 500;
const MAX_SEARCH = 200;

type Compare = (a: number, b: number) => number;
type Row = (row: number) => Value;

const failed = (answer: object | undefined): answer is Failed => answer !== undefined && "error" in answer;

/** An answer as it was when the file was made. One that failed fails in the same way. */
function asItWas<T extends object>(answer: T | Failed | undefined): T {
  if (answer === undefined) throw new Error("The file has no data for this.");
  if (!failed(answer)) return answer;
  const { status, code, message, details } = answer.error;
  throw new ApiError(status, code, message, details);
}

/** The groups of every cube, as rows: for each cube the group of each row, or -1. */
interface Table {
  count: number;
  groupIn: ArrayLike<number>[];
}

export class Engine implements Offline {
  private readonly cubes = new Map<number, Promise<Cube>>();
  private readonly values = new Map<number, Promise<Values>>();
  private readonly places = new Map<string, Map<string, number>>();
  private readonly when: When;
  private last: Promise<unknown> = Promise.resolve();

  private constructor(
    readonly file: ExportedFile,
    readonly model: Model,
  ) {
    this.when = { today: parseDay(file.about.today)!, calendar: file.about.calendar };
  }

  static async open(file: ExportedFile): Promise<Engine> {
    return new Engine(file, await unpackedJson<Model>(file.model));
  }

  private typeOf = (field: string) => this.model.fields[field]?.type;

  private listOf(list: number): Promise<Values> {
    if (!this.values.has(list)) this.values.set(list, Values.open(this.file.values[list]!));
    return this.values.get(list)!;
  }

  private cube(number: number): Promise<Cube> {
    if (!this.cubes.has(number)) {
      const about = { typeOf: (field: string) => this.typeOf(field) ?? ("string" as const), when: this.when, sketch: this.file.sketch };
      this.cubes.set(number, Cube.open(this.file.cubes[number]!, (list) => this.listOf(list), about));
    }
    return this.cubes.get(number)!;
  }

  /** One thing after another, with a moment for the browser to draw in between. */
  private inTurn<T>(work: () => T): Promise<T> {
    const mine = this.last.then(() => new Promise((resolve) => setTimeout(resolve))).then(work);
    this.last = mine.catch(() => undefined);
    return mine;
  }

  /** Whether what is chosen changes nothing for an item since the file was made. */
  private asAtFirst(item: Item, state: RelevantState): boolean {
    const { spec, state: first } = this.model;
    return JSON.stringify(relevantState(spec, item, first)) === JSON.stringify(state);
  }

  private itemOf = (id: string): Item | undefined => this.model.spec.items.find((item) => item.id === id);

  private chosenFor = (part: TilePart | SlicerPart, state: RelevantState): Source[] =>
    chosenFor(part, this.model.spec, state, this.model.kept, this.typeOf, this.when.calendar);

  // ---- what the dashboard asks -------------------------------------------------------

  async item(id: string, state: RelevantState): Promise<ItemData> {
    const part = this.model.parts.tile[id];
    const item = this.itemOf(id)!;
    if (!part || this.asAtFirst(item, state)) return asItWas(this.model.answers.tile[id]);
    const cubes = await Promise.all(part.cubes.map((number) => this.cube(number)));
    return this.inTurn(() => this.rowsOf(item, part, cubes, state));
  }

  fixed = (id: string): boolean => {
    const { still, kept } = this.model;
    const item = this.itemOf(id);
    return id in still || [...kept.controls, ...kept.slicers].includes(item && isSlicer(item) ? selectionKey(item) : id);
  };

  async options(id: string) {
    return asItWas(this.model.answers.control[id]);
  }

  async slicer({ slicerId, path, search, state }: SlicerRequest): Promise<SlicerOffer> {
    const part = this.model.parts.slicer[slicerId];
    const item = this.itemOf(slicerId)!;
    // One that stays as it was has no list of its other values in the file.
    if (this.fixed(slicerId)) return { kind: "values", values: [], truncated: false, label: part?.labels[0] ?? null };
    // One that lists what it did when the file was made has nothing for each of its values.
    if (!part && path.length > 0) return { kind: "values", values: [], truncated: false };
    if (!part || (path.length === 0 && !search && this.asAtFirst(item, state))) return asItWas(this.model.answers.slicer[slicerId]);
    const cube = await this.cube(part.cubes[0]!);
    return this.inTurn(() => this.offerOf(item, part, cube, state, path, search));
  }

  // ---- a tile ------------------------------------------------------------------------

  private rowsOf(item: Item, part: TilePart, cubes: Cube[], state: RelevantState): ItemData {
    const chosen = this.chosenFor(part, state);
    const groups = part.groups.map(([field, grain]): [string, Grain | null] => [field, grain && this.grainOf(item, part, field, grain, state)]);
    const filters = this.toApply(part, chosen.filter((source) => !source.highlights));
    const ask = (conditions: Condition[], whole = true) => this.table(item, part, cubes, groups, conditions, whole);
    const answer: ItemData = { ...ask(filters), itemId: item.id, columns: this.columnsOf(part, groups), rlsBypassed: false };
    const highlights = chosen.filter((source) => source.highlights).flatMap((source) => source.conditions);
    if (highlights.length > 0) {
      const { rows, truncated } = ask([...filters, ...highlights], false);
      answer.highlight = { rows, truncated };
    }
    const before = part.comparison && this.before(part.comparison, chosen);
    if (before) {
      const { field, from, to } = before;
      const range = { from: writeDay(from), to: writeDay(to) };
      const others = filters.filter((condition) => !isRangeOf(condition, field));
      answer.comparison = { mode: part.comparison!.mode, range, rows: ask([...others, { field, op: "in_range", range }]).rows };
    }
    return answer;
  }

  /** The period a date is shown by: the tile's, or the one a viewer chose. */
  private grainOf(item: Item, { grains }: TilePart, field: string, own: Grain, state: RelevantState): Grain {
    const chosen = grains && state.grains[item.id];
    if (!chosen || grains.includes(chosen)) return chosen || own;
    const message = `'${field}' allows these grains: ${grains.join(", ")}.`;
    throw new ApiError(422, "invalid_query", "The query is not valid.", [{ path: "/timeDimension/grain", message }]);
  }

  /** The measures of a tile that are close, and not exact. */
  private closeIn = ({ measures }: TilePart): Set<string> =>
    new Set(measures.filter(([, formula]) => leavesOf(formula).some((leaf) => this.model.approximate.includes(leaf))).map(([name]) => name));

  isClose = (id: string): boolean => {
    const part = this.model.parts.tile[id];
    return part !== undefined && this.closeIn(part).size > 0;
  };

  private columnsOf(part: TilePart, groups: [string, Grain | null][]): ItemData["columns"] {
    const close = this.closeIn(part);
    return part.columns.map((column, i) => ({
      ...column,
      ...(column.grain ? { grain: groups[i]![1] } : {}),
      ...(close.has(column.name) ? { label: `≈ ${column.label ?? column.name}` } : {}),
    }));
  }

  /** What is left to filter a cube by. Some of it was applied when the cube was made, but
   * never the dates of a KPI that compares with a period before: it has the days of both. */
  private toApply({ comparison }: TilePart, sources: Source[]): Condition[] {
    const field = comparison?.field;
    const own = (comparison?.ranges ?? []).map((range): Test => ({ field: field!, op: "in_range", range }));
    return [
      ...own,
      ...sources.flatMap(({ conditions, applied }) => (applied ? conditions.filter((condition) => field !== undefined && isRangeOf(condition, field)) : conditions)),
    ];
  }

  /** The period before the one that is chosen. Null when that has no beginning or no end, or
   * is not one run of days. */
  private before({ mode, apart, field: own, ranges }: NonNullable<TilePart["comparison"]>, chosen: Source[]) {
    const all: Condition[] = [
      ...(ranges ?? []).map((range): Test => ({ field: own!, op: "in_range", range })),
      ...chosen.filter((source) => !source.highlights).flatMap((source) => source.conditions),
    ];
    const ranged = all.filter((condition): condition is Test => "op" in condition && condition.op === "in_range");
    const field = ranged[0]?.field;
    if (field === undefined || apart.includes(field)) return null;
    if (all.some((condition) => "or" in condition && testsIn(condition).some((test) => test.field === field))) return null;
    let [from, to]: [number | null, number | null] = [null, null];
    for (const { range } of ranged.filter((test) => test.field === field)) {
      const [first, last] = daysOf(range!, this.when);
      from = from === null || first === null ? (from ?? first) : Math.max(from, first);
      to = to === null || last === null ? (to ?? last) : Math.min(to, last);
    }
    if (from === null || to === null || from > to) return null;
    const length = to - from + 1;
    const [first, last] = mode === "previous_period" ? [from - length, from - 1] : [yearBefore(from), yearBefore(to)];
    return first === null || last === null || first < FIRST_DAY ? null : { field, from: first, to: last };
  }

  /** The rows of a tile: its groups and measures, in order, and no more than its limit.
   * Without `whole`, every one of them in no order, for the part that is picked out. */
  private table(item: Item, part: TilePart, cubes: Cube[], fields: [string, Grain | null][], conditions: Condition[], whole: boolean) {
    const found = cubes.map((cube) => {
      const kept = cube.passing(conditions);
      const groups = cube.groups(fields);
      return { cube, kept, groups, seen: cube.seen(groups, kept) };
    });
    const { count, groupIn } = joined(found);

    const leaves = new Map<string, Row>();
    const leaf = (name: string): Row => {
      if (!leaves.has(name)) {
        const at = found.findIndex(({ cube }) => cube.measures(name));
        const { cube, groups, kept } = found[at]!;
        const total = cube.total(name, groups, kept);
        const groupOf = groupIn[at]!;
        leaves.set(name, (row) => (groupOf[row]! < 0 ? null : total(groupOf[row]!)));
      }
      return leaves.get(name)!;
    };
    const measure = (formula: Tree) => worksOut(formula, leaf);
    const measures = part.measures.map(([name, formula]) => ({ name, value: measure(formula) }));
    const groups = fields.map(([name, grain], i) => {
      // A row has its values from the first cube that has the row.
      const key = (row: number) => {
        for (const [n, { groups: one }] of found.entries()) if (groupIn[n]![row]! >= 0) return one.fields[i]!.keys[groupIn[n]![row]!]!;
        return 0;
      };
      const { shown, place } = found[0]!.groups.fields[i]!;
      return { name, grain, value: (row: number) => shown(key(row)), place: (row: number) => place(key(row)) };
    });

    let rows = Array.from({ length: count }, (_, row) => row);
    for (const [formula, { op, values = [] }] of part.having ?? []) {
      const value = measure(formula);
      rows = rows.filter((row) => passes(value(row), op, values as Value[]));
    }

    const sorts: Compare[] = (whole ? (part.sort ?? []) : []).map(({ field, dir }) => {
      const by = groups.find(({ name }) => name === field)?.place ?? measures.find(({ name }) => name === field)!.value;
      return inOrder(memo(by), dir === "desc" ? -1 : 1);
    });
    const time = groups.find(({ grain }) => grain);
    if (sorts.length === 0 && time) sorts.push(inOrder(time.place, 1));
    // Nothing else says which comes first, so what was first stays first.
    const others = groups.filter((group) => group !== time);
    const places = this.placesOf(item, part, others.map(({ name }) => name));
    if (others.length > 0) sorts.push(inOrder(memo((row) => places.get(JSON.stringify(others.map(({ value }) => value(row)))) ?? null), 1));
    sorts.push(...groups.map(({ place }) => inOrder(place, 1)));

    const limit = whole ? part.limit : MAX_HIGHLIGHT_ROWS;
    const shown = firstOf(rows, limit, (a, b) => {
      for (const compare of sorts) {
        const found = compare(a, b);
        if (found !== 0) return found;
      }
      return a - b;
    });
    return {
      rows: shown.map((row) => [...groups.map(({ value }) => value(row)), ...measures.map(({ value }) => plain(value(row)))]),
      rowCount: shown.length,
      truncated: rows.length > limit,
    };
  }

  /** Where the values of some fields first were in a tile, when the file was made. */
  private placesOf({ id }: Item, { columns }: TilePart, names: string[]): Map<string, number> {
    if (!this.places.has(id)) {
      const places = new Map<string, number>();
      const answer = this.model.answers.tile[id];
      const at = names.map((name) => columns.findIndex((column) => column.name === name));
      for (const row of (answer && !failed(answer) && answer.rows) || []) {
        const key = JSON.stringify(at.map((column) => row[column]));
        if (!places.has(key)) places.set(key, places.size);
      }
      this.places.set(id, places);
    }
    return this.places.get(id)!;
  }

  // ---- a slicer ------------------------------------------------------------------------

  private offerOf(item: Item, part: SlicerPart, cube: Cube, state: RelevantState, path: unknown[], search?: string): SlicerOffer {
    const levels = levelsOf(item);
    const level = levels[path.length];
    if (!level) throw new ApiError(422, "invalid_request", `'${item.id}' has no level below this one.`);
    const label = part.labels[path.length] ?? null;
    const conditions = this.chosenFor(part, state).flatMap((source) => (source.applied ? [] : source.conditions));
    const { type, sort = "asc" } = item.slicer!;
    if (type === "between" || type === "date") {
      const [min, max] = cube.ends(level.field, cube.passing(conditions)).map(plain) as (string | number | null)[];
      return { kind: "bounds", min: min ?? null, max: max ?? null, label };
    }
    if (path.length > 0) {
      const place = pathConditions(levels, path, this.typeOf, this.when.calendar);
      if (place.length === 0) throw new ApiError(422, "invalid_request", "There is no such place in the hierarchy.");
      conditions.push(...place);
    }
    const texts = search ? this.textsBelow(levels.slice(path.length)) : [];
    if (texts.length > 0) conditions.push({ or: texts.map((field) => [{ field, op: "contains", values: [search!.slice(0, MAX_SEARCH)] }]) });

    const kept = cube.passing(conditions, level.field);
    const groups = cube.groups([[level.field, level.grain ?? null]]);
    const { keys, shown, place } = groups.fields[0]!;
    const compare = inOrder((group) => place(keys[group]!), sort === "desc" ? -1 : 1);
    const all = [...cube.seen(groups, kept)];
    const values = firstOf(all, MAX_OPTIONS, compare).map((group) => shown(keys[group]!) as Chosen);
    return {
      kind: "values",
      values,
      truncated: all.length > MAX_OPTIONS,
      label,
      ...(level.grain ? { grain: level.grain } : {}),
      ...(search ? { searched: texts.length > 0 } : {}),
    };
  }

  /** The fields whose text a search looks through: a place is found by what is below it. */
  private textsBelow = (levels: Level[]): string[] => levels.filter(({ field, grain }) => !grain && this.typeOf(field) === "string").map(({ field }) => field);
}

// ---- rows ---------------------------------------------------------------------------------

const isRangeOf = (condition: Condition, field: string): boolean => "op" in condition && condition.op === "in_range" && condition.field === field;

/** What JSON has for a number that is not one. */
const plain = (value: Value): Value => (typeof value === "number" && !Number.isFinite(value) ? null : value);

/** The rows of several cubes put together: one for each group that any of them has. */
function joined(found: { groups: Groups; seen: Int32Array }[]): Table {
  if (found.length === 1) return { count: found[0]!.seen.length, groupIn: [found[0]!.seen] };
  const rows = new Map<string, number>();
  const groupIn = found.map(() => [] as number[]);
  for (const [cube, { groups, seen }] of found.entries()) {
    for (const group of seen) {
      const key = groups.fields.map(({ keys }) => keys[group]).join();
      const row = rows.get(key) ?? rows.size;
      rows.set(key, row);
      groupIn[cube]![row] = group;
    }
  }
  return { count: rows.size, groupIn: groupIn.map((groups) => Int32Array.from({ length: rows.size }, (_, row) => groups[row] ?? -1)) };
}

/** A condition on a measure. A blank only passes `is_null`. */
function passes(value: Value, op: string, values: Value[]): boolean {
  if (op === "is_null" || op === "is_not_null") return (value === null) === (op === "is_null");
  if (value === null) return false;
  const to = (other: Value) => order(value, other);
  const [first, second] = values as [Value, Value];
  switch (op) {
    case "eq":
      return to(first) === 0;
    case "neq":
      return to(first) !== 0;
    case "gt":
      return to(first) > 0;
    case "gte":
      return to(first) >= 0;
    case "lt":
      return to(first) < 0;
    case "lte":
      return to(first) <= 0;
    case "between":
      return to(first) >= 0 && to(second) <= 0;
    case "in":
      return values.some((other) => to(other) === 0);
    default:
      return !values.some((other) => to(other) === 0);
  }
}

/** Blanks are last, whichever way it goes. */
const inOrder =
  (by: Row, sign: 1 | -1): Compare =>
  (a, b) => {
    const [x, y] = [by(a), by(b)];
    if (x === null || y === null) return Number(x === null) - Number(y === null);
    return sign * order(x, y);
  };

function memo(by: Row): Row {
  const known = new Map<number, Value>();
  return (row) => {
    let value = known.get(row);
    if (value === undefined) known.set(row, (value = by(row)));
    return value;
  };
}

/** The first of some rows, in order. A few of very many are found without sorting all. */
export function firstOf(rows: number[], limit: number, compare: Compare): number[] {
  if (rows.length <= 4 * limit) return rows.sort(compare).slice(0, limit);
  // A heap of the first ones so far, with the last of them on top.
  const heap: number[] = [];
  const sink = (at: number) => {
    for (;;) {
      let last = at;
      for (const child of [2 * at + 1, 2 * at + 2]) if (child < heap.length && compare(heap[child]!, heap[last]!) > 0) last = child;
      if (last === at) return;
      [heap[at], heap[last]] = [heap[last]!, heap[at]!];
      at = last;
    }
  };
  for (const row of rows) {
    if (heap.length < limit) {
      heap.push(row);
      if (heap.length === limit) for (let at = limit >> 1; at >= 0; at--) sink(at);
    } else if (compare(row, heap[0]!) < 0) {
      heap[0] = row;
      sink(0);
    }
  }
  return heap.sort(compare);
}
