// Works out a measure's formula. In the file it is a tree of names and numbers
// (backend/opsis/exports/formulas.py), never text that is run as code. Every node gets
// what DuckDB gets, which the tests compare: blanks, numbers that are not one (0 / 0),
// and the decimals that numbers in a browser cannot hold.
import { ApiError } from "../../lib/api";

/** A blank is null. NaN and the infinite are numbers here, as they are in DuckDB. */
export type Value = number | string | boolean | null;
/** A value, or a list: the name of a node, and then what it is of. */
export type Tree = Value | Tree[];
type Of = (row: number) => Value;

/** As SQL orders values: NaN after every number, and equal to itself. Text by its bytes. */
export function order(a: Value, b: Value): number {
  if (typeof a === "string" && typeof b === "string") return orderText(a, b);
  const [x, y] = [Number(a), Number(b)];
  if (x < y) return -1;
  if (x > y) return 1;
  return x === y ? 0 : Number(Number.isNaN(x)) - Number(Number.isNaN(y));
}

/** In the order of their UTF-8 bytes, which is that of their code points. JavaScript
 * compares halves of those, and has the first halves of the highest ones too low. */
function orderText(a: string, b: string): number {
  const length = Math.min(a.length, b.length);
  for (let i = 0; i < length; i++) {
    const [x, y] = [a.charCodeAt(i), b.charCodeAt(i)];
    if (x !== y) return high(x) - high(y);
  }
  return a.length - b.length;
}
const high = (unit: number) => (unit < 0xd800 ? unit : unit < 0xe000 ? unit + 0x2000 : unit - 0x800);

/** A decimal without what adding and multiplying in binary left on it. */
const clean = (x: number): number => (Number.isInteger(x) || !Number.isFinite(x) ? x : Number(x.toPrecision(15)));

const fail = (message: string): never => {
  throw new ApiError(400, "query_failed", `The query could not be run: Out of Range Error: ${message}`);
};

/** Half goes away from zero. */
const whole = (x: number): number => (x < 0 ? -Math.round(-x) : Math.round(x));

function round(x: number, digits: number, exact: boolean): number {
  const scale = 10 ** Math.abs(digits);
  if (digits < 0) {
    const found = whole(x / scale) * scale;
    return Number.isFinite(found) ? found : 0;
  }
  const scaled = x * scale;
  const found = whole(exact ? clean(scaled) : scaled) / scale;
  return Number.isFinite(found) ? found : x;
}

function logarithm(x: number): number {
  if (x === 0) fail("cannot take logarithm of zero");
  if (x < 0) fail("cannot take logarithm of a negative number");
  return Math.log(x);
}

/** Of a number, or of two: blank when one of them is. */
const one =
  (work: (x: number) => Value) =>
  ([a]: Of[]): Of =>
  (row) => {
    const x = a!(row);
    return x === null ? null : work(x as number);
  };
const two =
  (work: (x: number, y: number) => Value) =>
  ([a, b]: Of[]): Of =>
  (row) => {
    const [x, y] = [a!(row), b!(row)];
    return x === null || y === null ? null : work(x as number, y as number);
  };

const compared =
  (holds: (order: number) => boolean) =>
  ([a, b]: Of[]): Of =>
  (row) => {
    const [x, y] = [a!(row), b!(row)];
    return x === null || y === null ? null : holds(order(x, y));
  };

/** The first by order of those that are not blank. */
const best =
  (sign: 1 | -1) =>
  (of: Of[]): Of =>
  (row) =>
    of.map((next) => next(row)).reduce((found, value) => (value === null ? found : found === null || sign * order(value, found) > 0 ? value : found), null);

const rounded =
  (exact: boolean) =>
  (of: Of[]): Of =>
    of.length > 1 ? two((x, digits) => round(x, digits, exact))(of) : one((x) => round(x, 0, exact))(of);

/** Every node there is, but for the leaves. */
const WORK: Record<string, (of: Of[]) => Of> = {
  "+": two((x, y) => x + y),
  "-": two((x, y) => x - y),
  "*": two((x, y) => x * y),
  "+ exact": two((x, y) => clean(x + y)),
  "- exact": two((x, y) => clean(x - y)),
  "* exact": two((x, y) => clean(x * y)),
  "/": two((x, y) => x / y),
  "%": two((x, y) => x % y),
  "% exact": two((x, y) => (y === 0 ? null : clean(x % y))),
  neg: one((x) => 0 - x),
  abs: one(Math.abs),
  round: rounded(false),
  "round exact": rounded(true),
  floor: one(Math.floor),
  ceil: one(Math.ceil),
  sign: one((x) => (Number.isNaN(x) ? 0 : Math.sign(x))),
  sqrt: one((x) => (x < 0 ? fail("cannot take square root of a negative number") : Math.sqrt(x))),
  power: two((x, y) => x ** y),
  ln: one(logarithm),
  // Of base 10, or of the base that comes first.
  log: (of) => (of.length > 1 ? two((base, x) => logarithm(x) / logarithm(base))(of) : one((x) => (logarithm(x), Math.log10(x)))(of)),
  "=": compared((found) => found === 0),
  "<>": compared((found) => found !== 0),
  ">": compared((found) => found > 0),
  ">=": compared((found) => found >= 0),
  "<": compared((found) => found < 0),
  "<=": compared((found) => found <= 0),
  // A blank is unknown: false and unknown is false, true or unknown is true.
  and: ([a, b]) => (row) => {
    const [x, y] = [a!(row), b!(row)];
    return x === false || y === false ? false : x === null || y === null ? null : true;
  },
  or: ([a, b]) => (row) => {
    const [x, y] = [a!(row), b!(row)];
    return x === true || y === true ? true : x === null || y === null ? null : false;
  },
  not: ([a]) => (row) => {
    const value = a!(row);
    return value === null ? null : !value;
  },
  "null?": ([a]) => (row) => a!(row) === null,
  in: ([a, ...listed]) => (row) => {
    const value = a!(row);
    if (value === null) return null;
    const found = listed.map((next) => next(row));
    return found.some((other) => other !== null && order(value, other) === 0) || (found.includes(null) ? null : false);
  },
  greatest: best(1),
  least: best(-1),
  coalesce: (of) => (row) => {
    for (const next of of) {
      const value = next(row);
      if (value !== null) return value;
    }
    return null;
  },
  nullif: ([a, b]) => (row) => {
    const [x, y] = [a!(row), b!(row)];
    return x !== null && y !== null && order(x, y) === 0 ? null : x;
  },
  // The default, and then each test with what it gives. Only what is taken is worked out.
  case: ([otherwise, ...pairs]) => (row) => {
    for (let i = 0; i < pairs.length; i += 2) if (pairs[i]!(row) === true) return pairs[i + 1]!(row);
    return otherwise!(row);
  },
};

export const KNOWN = new Set(["of", "text", ...Object.keys(WORK)]);

/** A formula as a function of a row. `leaf` gives the value of an aggregate. */
export function worksOut(tree: Tree, leaf: (ref: string) => Of): Of {
  if (!Array.isArray(tree)) return () => tree;
  const [name, ...rest] = tree;
  if (name === "of") return leaf(rest[0] as string);
  if (name === "text") return () => rest[0] as string;
  const work = WORK[String(name)];
  if (!work) throw new Error(`The file has a formula this viewer does not know (${String(name)}).`);
  return work(rest.map((next) => worksOut(next, leaf)));
}

/** The aggregates a formula is made of. */
export function leavesOf(tree: Tree): string[] {
  if (!Array.isArray(tree)) return [];
  const [name, ...rest] = tree;
  return name === "of" ? [rest[0] as string] : name === "text" ? [] : rest.flatMap(leavesOf);
}
