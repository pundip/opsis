// The data of an exported file: rows by every field something can filter by, with parts of
// numbers that add up. This filters the rows and adds up what is left. What a cube holds,
// and what the codes mean, is in backend/opsis/semantic/cube.py and exports/pack.py.
import { ApiError } from "../../lib/api";
import type { Grain } from "../../lib/semantic";
import { type Condition, type FieldType, type Scalar, type Test, testsIn } from "./conditions";
import { type Calendar, parseDay, periodStart, relativeDays, writeDay } from "./days";
import { type ColumnFile, type CubeFile, floatsOf, numbersOf, unpacked, unpackedJson } from "./file";
import { order, type Value } from "./formula";

/** What a code stands for when it is not a value: a blank, a value that is not named, and
 * no row at all. The first value of a list comes after them. */
export const [BLANK, OTHER, ABSENT, FIRST] = [0, 1, 2, 3];
/** Of a period: no day. */
const NO_DAY = -(2 ** 31);

const invalid = (message: string): never => {
  throw new ApiError(422, "invalid_query", "The query is not valid.", [{ message }]);
};
const written = (value: unknown) => (typeof value === "string" ? `'${value}'` : JSON.stringify(value));

/** The values of a field, each with a code. Every cube that has the field shares them. */
export class Values {
  private places?: Int32Array;

  constructor(
    /** Days are numbers, the days since 1970. */
    readonly all: readonly Scalar[],
    readonly days: boolean,
  ) {}

  static async open(text: string): Promise<Values> {
    const { values, days } = await unpackedJson<{ values: Scalar[]; days?: boolean }>(text);
    return new Values(values, days ?? false);
  }

  get codes(): number {
    return this.all.length + FIRST!;
  }

  /** A value as an answer has it. */
  shown(code: number): Scalar | null {
    if (code < FIRST!) return null;
    const value = this.all[code - FIRST!]!;
    return this.days ? writeDay(value as number) : value;
  }

  /** The day of a value, without its time. */
  day(code: number): number | null {
    if (code < FIRST!) return null;
    const value = this.all[code - FIRST!]!;
    return this.days ? (value as number) : parseDay(String(value).slice(0, 10));
  }

  /** The place of each code among the others, in order. */
  get order(): Int32Array {
    if (!this.places) {
      const sorted = this.all.map((_, i) => i).sort((a, b) => order(this.all[a]!, this.all[b]!));
      this.places = new Int32Array(this.codes);
      sorted.forEach((index, place) => (this.places![index + FIRST!] = place));
    }
    return this.places;
  }
}

// ---- which values pass a test -----------------------------------------------------------

/** Text in lower case as DuckDB has it: each character by itself. */
function lower(text: string): string {
  if (!/[\u0130\u03a3]/.test(text)) return text.toLowerCase();
  return [...text].map((char) => (char === "\u0130" ? "i" : char.toLowerCase())).join("");
}

/** A value of a test, as the field it is compared with has it. */
function read(value: unknown, type: FieldType): Scalar {
  if (type === "number") return typeof value === "number" && Number.isFinite(value) ? value : invalid(`Expected a number, got ${written(value)}.`);
  if (type === "boolean") return typeof value === "boolean" ? value : invalid(`Expected true or false, got ${written(value)}.`);
  if (type === "time") return parseDay(value) ?? invalid(`Expected a date such as 2026-01-31, got ${written(value)}.`);
  return String(value);
}

/** What the day that relative dates count from is, and how periods begin. */
export interface When {
  today: number;
  calendar: Calendar;
}

/** The days of a range, both ends included. */
export function daysOf({ relative, from, to }: NonNullable<Test["range"]>, { today, calendar }: When): [number | null, number | null] {
  if (relative !== undefined) return relativeDays(relative, today, calendar) ?? invalid(`There is no range of dates called ${written(relative)}.`);
  const ends = [from, to].map((day) => (day === undefined ? null : (parseDay(day) ?? invalid("Dates must look like 2026-01-31."))));
  const [first, last] = ends as [number | null, number | null];
  if (first !== null && last !== null && first > last) invalid("`from` is after `to`.");
  return [first, last];
}

/** For each code, 1 when its value passes. A blank only passes `is_null`, and one without
 * its name only what any value not listed passes. */
export function passing(values: Values, type: FieldType, test: Test, when: When): Uint8Array {
  const pass = new Uint8Array(values.codes);
  const each = (passes: (value: Scalar, code: number) => boolean) => {
    values.all.forEach((value, i) => (pass[i + FIRST!] = Number(passes(value, i + FIRST!))));
    return pass;
  };
  const wanted = (test.values ?? []).map((value) => read(value, type));
  switch (test.op) {
    case "is_null":
      pass[BLANK!] = 1;
      return pass;
    case "is_not_null":
      pass[OTHER!] = 1;
      return each(() => true);
    case "in_range": {
      const [from, to] = daysOf(test.range!, when);
      return each((_, code) => {
        const day = values.day(code);
        return day !== null && (from === null || day >= from) && (to === null || day <= to);
      });
    }
    case "contains": {
      const text = lower(String(wanted[0]));
      return each((value) => lower(String(value)).includes(text));
    }
    case "between":
      return each((value) => order(value, wanted[0]!) >= 0 && order(value, wanted[1]!) <= 0);
    case "gte":
      return each((value) => order(value, wanted[0]!) >= 0);
    case "lte":
      return each((value) => order(value, wanted[0]!) <= 0);
    default: {
      const listed = new Set(wanted);
      const without = test.op === "not_in";
      pass[OTHER!] = Number(without);
      // A day is the same as a time at its midnight, and no other time of it.
      const plain = (value: Scalar, code: number) => (type !== "time" || values.days ? value : /T00:00:00$/.test(String(value)) ? values.day(code)! : String(value));
      return each((value, code) => listed.has(plain(value, code)) !== without);
    }
  }
}

// ---- a cube -------------------------------------------------------------------------------

/** The rows of a cube put in groups. */
export interface Groups {
  count: number;
  /** The group of each row. */
  of: Int32Array;
  fields: GroupedBy[];
}

/** One field that rows are grouped by. */
export interface GroupedBy {
  /** For each group, what it has of this field: a code, or the first day of a period. */
  keys: Int32Array;
  shown: (key: number) => Scalar | null;
  /** The place of a key among the others. Null for a blank, which is always last. */
  place: (key: number) => number | null;
}

/** What a part of a measure is for each group. */
type Totals = (group: number) => Value;

interface Numbers {
  values: Float64Array;
  blank: Uint8Array | null;
  /** The values are this many times what they stand for, and whole: they add up exactly. */
  scale: number;
}
interface Lists {
  ids: Int32Array;
  /** Where the list of each row begins, and where the last one ends. */
  starts: Int32Array;
}

export class Cube {
  private readonly starts: number[] = [];
  private readonly kept = new Map<string, unknown>();

  private constructor(
    private readonly file: CubeFile,
    private readonly bytes: Uint8Array,
    private readonly values: Values[],
    private readonly typeOf: (field: string) => FieldType,
    private readonly when: When,
    private readonly sketch: { registers: number; rankBits: number },
  ) {
    let at = 0;
    for (const [width, count] of file.streams) {
      this.starts.push(at);
      at += width * count;
    }
  }

  static async open(
    file: CubeFile,
    values: (list: number) => Promise<Values>,
    about: { typeOf: (field: string) => FieldType; when: When; sketch: { registers: number; rankBits: number } },
  ): Promise<Cube> {
    const lists = new Set(Object.values(file.columns).flatMap((column) => ("members" in column ? Object.values(column.members) : [column]).flatMap((one) => ("values" in one ? [one.values] : []))));
    const known: Values[] = [];
    const [bytes] = await Promise.all([unpacked(file.data), ...[...lists].map(async (list) => (known[list] = await values(list)))]);
    return new Cube(file, bytes, known, about.typeOf, about.when, about.sketch);
  }

  get rows(): number {
    return this.file.rows;
  }

  has = (field: string): boolean => field in this.file.fields;
  measures = (name: string): boolean => name in this.file.parts;

  /** Something worked out once. */
  private once<T>(name: string, make: () => T): T {
    if (!this.kept.has(name)) this.kept.set(name, make());
    return this.kept.get(name) as T;
  }

  private whole = (stream: number): Int32Array =>
    this.once(`stream ${stream}`, () => {
      const about = this.file.streams[stream]!;
      return numbersOf(this.bytes, this.starts[stream]!, about, new Int32Array(about[1]));
    });

  private column = <K extends string>(name: string): Extract<ColumnFile, Record<K, unknown>> => this.file.columns[name] as Extract<ColumnFile, Record<K, unknown>>;

  // ---- filtering ----

  /** 1 for each row that passes every condition. Null: they all do. A condition on a field
   * that is not here is on nothing this cube measures. With `present`, a row must also have
   * a row of that field's table. */
  passing(conditions: readonly Condition[], present?: string): Uint8Array | null {
    const byColumn = new Map<string, Condition[]>();
    for (const condition of conditions) {
      const places = testsIn(condition).map(({ field }) => this.file.fields[field]);
      if (places.some((place) => place === undefined)) continue;
      const column = places[0]!.length > 1 ? places[0]![0] : "";
      byColumn.set(column, [...(byColumn.get(column) ?? []), condition]);
    }
    const tables: [codes: Int32Array, pass: Uint8Array][] = [];
    for (const [column, several] of byColumn) if (column) tables.push([this.whole(this.column<"members">(column).codes), this.listsPassing(column, several)]);
    if (present !== undefined) {
      const { codes, values } = this.column<"values">(this.file.fields[present]![0]);
      tables.push([this.whole(codes), new Uint8Array(this.values[values]!.codes).fill(1).fill(0, ABSENT, FIRST)]);
    }
    const own = byColumn.get("");
    if (!own && tables.length === 0) return null;
    const kept = this.allOf(own ?? [], this.rows, (field) => this.column<"values">(this.file.fields[field]![0]));
    for (const [codes, pass] of tables) keep(kept, codes, pass);
    return kept;
  }

  /** For each list of a column, whether one of the combinations of values in it passes every
   * condition. The first list is that of a row with nothing related to it. */
  private listsPassing(column: string, conditions: Condition[]): Uint8Array {
    const { lengths, rows, members } = this.column<"members">(column);
    const count = this.file.streams[Object.values(members)[0]!.codes]![1];
    const passes = this.allOf(conditions, count, (field) => members[this.file.fields[field]![1]!]!);
    const [long, listed] = [this.whole(lengths), this.whole(rows)];
    const found = new Uint8Array(long.length + 1);
    let at = 0;
    for (let list = 0; list < long.length; list++) {
      for (const end = at + long[list]!; at < end; at++) if (passes[listed[at]!]) found[list + 1] = 1;
    }
    return found;
  }

  private allOf(conditions: Condition[], count: number, columnOf: (field: string) => { codes: number; values: number }): Uint8Array {
    const coded = (test: Test): [Int32Array, Uint8Array] => {
      const { codes, values } = columnOf(test.field);
      return [this.whole(codes), passing(this.values[values]!, this.typeOf(test.field), test, this.when)];
    };
    const kept = new Uint8Array(count).fill(1);
    for (const condition of conditions) {
      const groups = "or" in condition ? condition.or : [[condition]];
      const one = new Set(groups.flat().map((test) => test.field)).size === 1;
      if (one) {
        // All of it is about one field: whether each of its values passes is enough.
        const [codes] = coded(groups[0]![0]!);
        const any = groups.map((group) => group.map((test) => coded(test)[1]).reduce((a, b) => a.map((ok, i) => ok & b[i]!)));
        keep(kept, codes, any.reduce((a, b) => a.map((ok, i) => ok | b[i]!)));
        continue;
      }
      // To look at a field of another table, the server joins it: that drops the rows with
      // nothing there, also where another test of the same condition would have kept them.
      const fields = new Map(groups.flat().map((test) => [test.field, coded(test)[0]]));
      const some = new Uint8Array(count);
      for (const group of groups) {
        const tests = group.map(coded);
        for (let i = 0; i < count; i++) {
          for (let n = 0, ok = 1 - some[i]!; ok; n++) {
            if (n === tests.length) some[i] = 1;
            ok = n < tests.length ? tests[n]![1][tests[n]![0][i]!]! : 0;
          }
        }
      }
      for (const codes of fields.values()) for (let i = 0; i < count; i++) if (codes[i] === ABSENT) some[i] = 0;
      for (let i = 0; i < count; i++) kept[i]! &= some[i]!;
    }
    return kept;
  }

  // ---- grouping ----

  groups(fields: readonly [field: string, grain: Grain | null][]): Groups {
    return this.once(`groups ${JSON.stringify(fields)}`, () => {
      let of: Int32Array = new Int32Array(this.rows);
      let count = this.rows > 0 || fields.length === 0 ? 1 : 0;
      const grouped = fields.map(([field, grain]) => this.grouped(field, grain));
      for (const { codes, size } of grouped) [of, count] = together(of, count, codes, size);
      // A row of each group, for its values.
      const first = new Int32Array(count);
      for (let row = of.length - 1; row >= 0; row--) first[of[row]!] = row;
      return {
        count,
        of,
        fields: grouped.map(({ codes, keys, shown, place }) => ({
          keys: first.map((row) => keys(codes[row]!)),
          shown,
          place,
        })),
      };
    });
  }

  private grouped(field: string, grain: Grain | null) {
    const column = this.column<"values">(this.file.fields[field]![0]);
    const codes = this.whole(column.codes);
    const values = this.values[column.values]!;
    if (grain === null) {
      const places = values.order;
      return {
        codes,
        size: values.codes,
        keys: (code: number) => code,
        shown: (key: number) => values.shown(key),
        place: (key: number) => (key < FIRST! ? null : places[key]!),
      };
    }
    // Each value by the first day of its period.
    const numbers = new Map<number, number>();
    const starts: number[] = [];
    const ofCode = Int32Array.from({ length: values.codes }, (_, code) => {
      const day = values.day(code);
      const start = (day === null ? null : periodStart(day, grain, this.when.calendar)) ?? NO_DAY;
      if (!numbers.has(start)) numbers.set(start, starts.push(start) - 1);
      return numbers.get(start)!;
    });
    return {
      codes: codes.map((code) => ofCode[code]!),
      size: starts.length,
      keys: (number: number) => starts[number]!,
      shown: (key: number) => (key === NO_DAY ? null : writeDay(key)),
      place: (key: number) => (key === NO_DAY ? null : key),
    };
  }

  // ---- adding up ----

  /** The groups with a row that is kept. Without a field there is one group, kept or not. */
  seen(groups: Groups, kept: Uint8Array | null): Int32Array {
    if (groups.fields.length === 0) return new Int32Array(1);
    const seen = new Uint8Array(groups.count);
    for (let row = 0; row < this.rows; row++) if (!kept || kept[row]) seen[groups.of[row]!] = 1;
    let count = 0;
    for (const one of seen) count += one;
    const found = new Int32Array(count);
    for (let group = 0, at = 0; group < groups.count; group++) if (seen[group]) found[at++] = group;
    return found;
  }

  /** An aggregate for each group, over the rows that are kept. */
  total(name: string, groups: Groups, kept: Uint8Array | null): Totals {
    const parts = this.file.parts[name]!.map(([kind, column]): Totals => {
      if (kind === "list") return this.distinct(column, groups, kept);
      if (kind === "sketch") return this.sketched(column, groups, kept);
      if (kind === "sum" || kind === "count") return this.sum(column, kind === "count", groups, kept);
      return this.extreme(column, kind === "max" ? 1 : -1, groups, kept);
    });
    const [sum, count] = parts;
    if (!count) return sum!;
    return (group) => {
      const number = count(group) as number;
      return number === 0 ? null : (sum!(group) as number) / number;
    };
  }

  /** The lowest and the highest value of a field: of a date, the first and the last day.
   * The cube has those of each row, or the values themselves where something else uses them. */
  ends(field: string, kept: Uint8Array | null): Value[] {
    const values = this.file.fields[field]?.[0];
    const parts = this.file.parts[field] ?? [["min", values!], ["max", values!]];
    return parts.map(([kind, column]) => {
      const end = this.extreme(column, kind === "max" ? 1 : -1, this.groups([]), kept)(0);
      return typeof end === "string" ? end.slice(0, 10) : end;
    });
  }

  private numbers(name: string): Numbers {
    return this.once(`numbers ${name}`, () => {
      const column = this.file.columns[name]!;
      if ("float" in column) {
        const values = floatsOf(this.bytes, this.starts[column.float]!, this.rows);
        // A blank is a NaN with a mark, and not a number that is not one.
        const bits = new Uint32Array(values.buffer);
        return { values, blank: new Uint8Array(this.rows).map((_, row) => Number(bits[2 * row] === 1 && bits[2 * row + 1] === 0x7ff80000)), scale: 1 };
      }
      const { number, low, digits, blanks } = this.column<"number">(name);
      const values = numbersOf(this.bytes, this.starts[number]!, this.file.streams[number]!, new Float64Array(this.rows));
      const blank = blanks ? new Uint8Array(this.rows) : null;
      for (let row = 0; row < this.rows; row++) {
        if (blank && values[row] === 0) blank[row] = 1;
        else values[row]! += low - blanks;
      }
      return { values, blank, scale: 10 ** digits };
    });
  }

  private sum(name: string, counts: boolean, { of, count }: Groups, kept: Uint8Array | null): Totals {
    const { values, blank, scale } = this.numbers(name);
    const sums = new Float64Array(count);
    const any = new Uint8Array(count);
    for (let row = 0; row < this.rows; row++) {
      if ((kept && !kept[row]) || (blank && blank[row])) continue;
      const group = of[row]!;
      sums[group]! += values[row]!;
      any[group] = 1;
    }
    return (group) => (any[group] || counts ? sums[group]! / scale : null);
  }

  /** The lowest or the highest: of numbers, or of what codes stand for. */
  private extreme(name: string, sign: 1 | -1, { of, count }: Groups, kept: Uint8Array | null): Totals {
    const column = this.file.columns[name]!;
    const best = new Int32Array(count).fill(-1); // the row it is in
    const compare = (blank: (row: number) => boolean, isBetter: (row: number, than: number) => boolean) => {
      for (let row = 0; row < this.rows; row++) {
        if ((kept && !kept[row]) || blank(row)) continue;
        const group = of[row]!;
        if (best[group] === -1 || isBetter(row, best[group]!)) best[group] = row;
      }
    };
    if ("values" in column) {
      const codes = this.whole(column.codes);
      const values = this.values[column.values]!;
      const places = values.order;
      compare(
        (row) => codes[row]! < FIRST!,
        (row, than) => sign * (places[codes[row]!]! - places[codes[than]!]!) > 0,
      );
      return (group) => (best[group] === -1 ? null : values.shown(codes[best[group]!]!));
    }
    const { values, blank, scale } = this.numbers(name);
    compare(
      (row) => blank !== null && blank[row] === 1,
      (row, than) => sign * order(values[row]!, values[than]!) > 0,
    );
    return (group) => (best[group] === -1 ? null : values[best[group]!]! / scale);
  }

  private lists(name: string): Lists {
    return this.once(`lists ${name}`, () => {
      const { ids, lengths } = this.column<"ids">(name);
      const starts = new Int32Array(this.rows + 1);
      this.whole(lengths).forEach((length, row) => (starts[row + 1] = starts[row]! + length));
      return { ids: this.whole(ids), starts };
    });
  }

  /** Runs through what is in the lists of each group's rows, one group after the other. */
  private perGroup(name: string, { of, count }: Groups, kept: Uint8Array | null, begin: () => void, add: (id: number) => void, end: () => number): Totals {
    const { ids, starts } = this.lists(name);
    const from = new Int32Array(count + 1);
    for (let row = 0; row < this.rows; row++) if (!kept || kept[row]) from[of[row]! + 1]! += 1;
    for (let group = 0; group < count; group++) from[group + 1]! += from[group]!;
    const rows = new Int32Array(from[count]!);
    const next = from.slice();
    for (let row = 0; row < this.rows; row++) if (!kept || kept[row]) rows[next[of[row]!]!++] = row;
    const found = new Float64Array(count);
    for (let group = 0; group < count; group++) {
      begin();
      for (let i = from[group]!; i < from[group + 1]!; i++) {
        const row = rows[i]!;
        for (let at = starts[row]!; at < starts[row + 1]!; at++) add(ids[at]!);
      }
      found[group] = end();
    }
    return (group) => found[group]!;
  }

  private distinct(name: string, groups: Groups, kept: Uint8Array | null): Totals {
    let most = 0;
    for (const id of this.lists(name).ids) most = Math.max(most, id);
    const seenIn = new Int32Array(most + 1).fill(-1);
    let [group, count] = [-1, 0];
    const begin = () => [group, count] = [group + 1, 0];
    const add = (id: number) => {
      if (seenIn[id] === group) return;
      seenIn[id] = group;
      count++;
    };
    return this.perGroup(name, groups, kept, begin, add, () => count);
  }

  private sketched(name: string, groups: Groups, kept: Uint8Array | null): Totals {
    const { registers, rankBits } = this.sketch;
    const ranks = new Uint8Array(registers);
    const most = 64 - Math.log2(registers) + 1;
    let having: number[] = []; // how many registers have each rank
    const begin = () => {
      ranks.fill(0);
      having = [registers, ...Array<number>(most).fill(0)];
    };
    const add = (entry: number) => {
      const [register, rank] = [entry >> rankBits, entry & (2 ** rankBits - 1)];
      if (rank <= ranks[register]!) return;
      having[ranks[register]!]! -= 1;
      having[rank]! += 1;
      ranks[register] = rank;
    };
    return this.perGroup(name, groups, kept, begin, add, () => Math.round(estimate(having)));
  }
}

function keep(kept: Uint8Array, codes: Int32Array, pass: Uint8Array): void {
  for (let i = 0; i < kept.length; i++) kept[i]! &= pass[codes[i]!]!;
}

/** Rows in groups by two things: the group they are in, and a number below `size`. */
function together(of: Int32Array, count: number, codes: Int32Array, size: number): [Int32Array, number] {
  const found = new Int32Array(of.length);
  let next = 0;
  if (count * size <= Math.max(2 ** 20, 4 * of.length)) {
    const numbers = new Int32Array(count * size);
    for (let row = 0; row < of.length; row++) {
      const both = of[row]! * size + codes[row]!;
      found[row] = (numbers[both] ||= ++next) - 1;
    }
  } else {
    const numbers = new Map<number, number>();
    for (let row = 0; row < of.length; row++) {
      const both = of[row]! * size + codes[row]!;
      let number = numbers.get(both);
      if (number === undefined) numbers.set(both, (number = next++));
      found[row] = number;
    }
  }
  return [found, next];
}

/** How many different values made a sketch, from how many registers have each rank: the
 * improved estimator of O. Ertl, "New cardinality estimation algorithms for HyperLogLog
 * sketches" (2017). It needs no corrections for few or many values. */
export function estimate(having: readonly number[]): number {
  const registers = having.reduce((a, b) => a + b);
  const last = having.length - 1;
  let z = registers * tau(1 - having[last]! / registers);
  for (let rank = last - 1; rank >= 1; rank--) z = 0.5 * (z + having[rank]!);
  z += registers * sigma(having[0]! / registers);
  return registers ** 2 / (2 * Math.LN2 * z);
}

function sigma(x: number): number {
  if (x === 1) return Infinity;
  for (let [y, z] = [1, x]; ; y += y) {
    x *= x;
    const before = z;
    z += x * y;
    if (z === before) return z;
  }
}

function tau(x: number): number {
  if (x === 0 || x === 1) return 0;
  for (let [y, z] = [1, 1 - x]; ; ) {
    x = Math.sqrt(x);
    const before = z;
    y *= 0.5;
    z -= (1 - x) ** 2 * y;
    if (z === before) return z / 3;
  }
}
