// The engine of an exported file against the server. backend/tests/offline_cases.py makes
// dashboards at random with what Opsis shows in them, and the small rules with their
// answers. Here the engine is asked the same. More of them, or others:
//
//   python -m tests.offline_cases 300 2 > /tmp/more.json.gz   (in the api container)
//   OPSIS_CASES=/tmp/more.json.gz npx vitest run src/offline
import { readFileSync } from "node:fs";
import { gunzipSync } from "node:zlib";
import { describe, expect, it } from "vitest";
import { ApiError } from "../../lib/api";
import type { Item } from "../../lib/dashboard";
import { isSlicer, relevantState, selectionKey } from "../../lib/interactions";
import type { Grain } from "../../lib/semantic";
import { type Condition, type FieldType, slicerConditions, testsIn } from "./conditions";
import { type Calendar, parseDay, periodEnd, periodStart, relativeDays, writeDay } from "./days";
import { Engine, firstOf } from "./engine";
import type { ExportedFile, Model } from "./file";
import { KNOWN, type Tree, type Value, order, worksOut } from "./formula";

interface Shown {
  // A tile, with every row it has.
  columns?: { name: string; label?: string | null }[];
  rows?: unknown[][];
  limit: number;
  sort: string[];
  highlight?: { rows: unknown[][] };
  comparison?: { range: object; rows: unknown[][] };
  // A slicer.
  path?: unknown[];
  search?: string | null;
  kind?: string;
  values?: unknown[];
  min?: unknown;
  max?: unknown;
  // Or neither.
  error?: string;
}
interface Cases {
  rules: {
    calendars: Calendar[];
    periods: [calendar: number, day: string, grain: Grain, first: string | null, last: string | null][];
    ranges: [calendar: number, today: string, name: string, from: string | null, to: string | null][];
    selections: [slicer: Item, selected: unknown, found: Condition[] | string][];
    formulas: [text: string, tree: Tree, rows: unknown[][]][];
    nodes: string[];
  };
  dashboards: { file: ExportedFile; asked: { state: Model["state"]; shown: Record<string, Shown> }[] }[];
}

const where = process.env.OPSIS_CASES ?? new URL("../../../../backend/tests/offline_cases.json.gz", import.meta.url);
const { rules, dashboards } = JSON.parse(gunzipSync(readFileSync(where)).toString()) as Cases;

/** Numbers that were added up in another order are as good as equal. */
function same(one: unknown, other: unknown): boolean {
  if (typeof one !== "number" || typeof other !== "number") return one === other;
  return Object.is(one, other) || one === other || Math.abs(one - other) <= 1e-9 * Math.max(1, Math.abs(one), Math.abs(other));
}
const sameRow = (one: unknown[], other: unknown[]) => one.length === other.length && one.every((value, i) => same(value, other[i]));

/** Rows that are not among others, each of those counted once. */
function missing(rows: unknown[][], among: unknown[][]): unknown[][] {
  const rest = [...among];
  return rows.filter((row) => {
    const at = rest.findIndex((other) => sameRow(row, other));
    if (at >= 0) rest.splice(at, 1);
    return at < 0;
  });
}

const codeOf = (error: unknown): string => {
  if (error instanceof ApiError) return error.code;
  throw error;
};

describe("the same small rules as the server", () => {
  const day = (text: string | null) => (text === null ? null : parseDay(text));

  it("has the same periods", () => {
    for (const [calendar, date, grain, first, last] of rules.periods) {
      const start = periodStart(parseDay(date)!, grain, rules.calendars[calendar]!);
      const end = start === null ? null : periodEnd(start, grain);
      const found = start === null || end === null ? [null, null] : [writeDay(start), writeDay(end)];
      expect([date, grain, ...found]).toEqual([date, grain, first, last]);
    }
  });

  it("has the same ranges", () => {
    for (const [calendar, today, name, from, to] of rules.ranges) {
      expect([today, name, ...relativeDays(name, parseDay(today)!, rules.calendars[calendar]!)!]).toEqual([today, name, day(from), day(to)]);
    }
  });

  it("makes the same conditions of a selection", () => {
    const types: Record<string, FieldType> = { word: "string", town: "string", amount: "number", open: "boolean", day: "time" };
    for (const [slicer, selected, expected] of rules.selections) {
      let found: Condition[] | string;
      try {
        found = slicerConditions(slicer, selected, (field) => types[field.split(".")[1]!], { ...rules.calendars[0]!, fiscalYearStartMonth: 7 });
      } catch (error) {
        found = codeOf(error);
      }
      expect([slicer.slicer, selected, found]).toEqual([slicer.slicer, selected, expected]);
    }
  });

  it("knows every node a formula can have", () => {
    expect([...KNOWN].sort()).toEqual(rules.nodes);
  });

  const number = (value: unknown) => (typeof value === "string" && /^-?(nan|inf)$/.test(value) ? Number(value.replace("nan", "NaN").replace("inf", "Infinity")) : value) as Value;
  it.each(rules.formulas)("works out %s", (_, tree, rows) => {
    for (const [a, b, c, expected] of rows) {
      const given: Record<string, Value> = { a: number(a), b: number(b), c: number(c) };
      let found: unknown;
      try {
        found = worksOut(tree, (ref) => () => given[ref.split(".")[1]!]!)(0);
      } catch (error) {
        codeOf(error);
        found = { error: (error as Error).message.replace("The query could not be run: ", "") };
      }
      const wanted = typeof expected === "object" && expected !== null ? expected : number(expected);
      expect([a, b, c, same(found, wanted) ? wanted : found]).toEqual([a, b, c, wanted]);
    }
  });
});

describe("the same answers as the server", () => {
  let [tiles, offers, highlighted, compared, failed, left] = [0, 0, 0, 0, 0, 0];

  /** Everything that is not as Opsis shows it, in words. */
  async function differences(engine: Engine, item: Item, state: Model["state"], shown: Shown): Promise<string[]> {
    const { spec, still, kept, parts } = engine.model;
    const offered = isSlicer(item);
    // One that lists a field of which a row may have several values offers what it did.
    const static_ = offered && !shown.error && !(item.id in parts.slicer);
    if (static_ || (offered ? kept.slicers.includes(selectionKey(item)) : item.id in still)) {
      left++; // it stays as it was
      return [];
    }
    const relevant = relevantState(spec, item, state);
    const wrong: string[] = [];
    const check = (name: string, found: unknown, expected: unknown) => {
      if (JSON.stringify(found) !== JSON.stringify(expected)) wrong.push(`${name}: ${JSON.stringify(found)}, not ${JSON.stringify(expected)}`);
    };
    let found;
    try {
      found = offered
        ? await engine.slicer({ slicerId: item.id, path: shown.path ?? [], search: shown.search ?? undefined, state: relevant })
        : await engine.item(item.id, relevant);
    } catch (error) {
      failed++;
      check("the error", codeOf(error), shown.error ?? "none");
      return wrong;
    }
    if (shown.error) return [`no error, and not ${shown.error}`];
    if ("kind" in found) {
      offers++;
      check("the kind", found.kind, shown.kind);
      if (found.kind === "bounds") check("the ends", [found.min, found.max], [shown.min, shown.max]);
      else {
        check("the values", found.values, shown.values!.slice(0, 500));
        check("truncated", found.truncated, shown.values!.length > 500);
      }
      return wrong;
    }
    tiles++;
    const all = shown.rows!;
    check("the columns", found.columns, shown.columns!.map((column, i) => ({ ...column, label: found.columns[i]?.label?.startsWith("≈ ") ? `≈ ${column.label}` : column.label })));
    check("how many rows", found.rows.length, Math.min(shown.limit, all.length));
    check("truncated", found.truncated, all.length > shown.limit);
    check("rows that should not be there", missing(found.rows, all), []);
    const keys = shown.sort.map((name) => shown.columns!.findIndex((column) => column.name === name));
    const sorted = (rows: unknown[][]) => rows.slice(0, shown.limit).map((row) => keys.map((key) => row[key]));
    if (sorted(found.rows).some((row, i) => !sameRow(row, sorted(all)[i] ?? []))) wrong.push("the order of the rows");
    for (const part of ["highlight", "comparison"] as const) {
      const [has, wanted] = [found[part], shown[part]];
      if (!has !== !wanted) wrong.push(`${part}: ${has ? "there, and it should not be" : "not there"}`);
      if (!has || !wanted) continue;
      if (part === "highlight") highlighted++;
      else compared++;
      check(`rows of the ${part} that should not be there`, missing(has.rows, wanted.rows), []);
      check(`rows that are not in the ${part}`, missing(wanted.rows, has.rows), []);
      if ("range" in has && "range" in wanted) check("the period before", has.range, wanted.range);
    }
    return wrong;
  }

  it.each(dashboards.map((board, i) => [i, board] as const))("dashboard %i", async (_, { file, asked }) => {
    const engine = await Engine.open(file);
    // What was chosen when the file was made has its answers in the file. They are not
    // looked at: with another first choice, the engine works out everything.
    engine.model.state = { ...engine.model.state, filters: { other: 1 } };
    for (const [turn, { state, shown }] of asked.entries()) {
      for (const item of engine.model.spec.items) {
        const wrong = await differences(engine, item, state, shown[item.id]!);
        const about = { turn, item, state, part: engine.model.parts[isSlicer(item) ? "slicer" : "tile"][item.id] };
        expect(wrong, JSON.stringify(about, null, 1)).toEqual([]);
      }
    }
  });

  it("had something to compare", () => {
    console.info(`${tiles} tiles, ${offers} slicers, ${highlighted} highlights, ${compared} comparisons, ${failed} errors, ${left} left as they were`);
    for (const count of [tiles, offers, highlighted, compared, failed]) expect(count).toBeGreaterThan(0);
  });
});

it("shows what is in the file until something else is chosen", async () => {
  const engine = await Engine.open(dashboards[0]!.file);
  const { spec, state, answers } = engine.model;
  const tile = spec.items.find((item) => Array.isArray((answers.tile[item.id] as { rows?: unknown })?.rows))!;
  expect(await engine.item(tile.id, relevantState(spec, tile, state))).toBe(answers.tile[tile.id]);
  answers.tile[tile.id] = { error: { status: 400, code: "query_failed", message: "No." } };
  await expect(engine.item(tile.id, relevantState(spec, tile, state))).rejects.toThrow(new ApiError(400, "query_failed", "No."));
});

it("finds the first of many rows as sorting them all does", () => {
  const value = Array.from({ length: 5000 }, (_, i) => (i * 7919) % 613);
  const compare = (a: number, b: number) => order(value[a]!, value[b]!) || a - b;
  const rows = value.map((_, i) => i);
  for (const limit of [1, 2, 3, 10, 100, 1000, 4999, 5000, 9000]) expect(firstOf([...rows], limit, compare)).toEqual([...rows].sort(compare).slice(0, limit));
});

it("reads every condition it is given", () => {
  const range = { from: "2026-07-01" };
  const both: Condition = { or: [[{ field: "a.b", op: "in_range", range }], [{ field: "a.c", op: "is_null" }]] };
  expect(testsIn(both).map(({ field }) => field)).toEqual(["a.b", "a.c"]);
});
