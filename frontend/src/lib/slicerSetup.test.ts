import { describe, expect, it } from "vitest";
import { type Binding, type Item, type Manifest, type SlicerOptions, tableOf } from "./dashboard";
import type { Field, Grain } from "./semantic";
import { SLICER_KINDS, bind, has, kindFor, suits, withField, withLevels, withOptions, withType } from "./slicerSetup";
import { asDefault } from "./slicers";

const field = (ref: string, type: Field["type"], extra: Partial<Field> = {}): Field => ({
  ref, type, kind: "dimension", label: ref, dataset: ref.split(".")[0]!, ...extra,
});
const ALL: Grain[] = ["day", "week", "month", "quarter", "year", "fiscal_month", "fiscal_quarter", "fiscal_year"];
const region = field("donors.region", "string");
const age = field("donors.age", "number");
const given = field("gifts.gift_date", "time", { grains: ALL });
const fields = [region, age, given, field("gifts.total", "number", { kind: "measure" })];
const slicer = (options: Partial<SlicerOptions> = {}, bindings: Binding[] = ["donors.region"], extra: Partial<Item> = {}): Item => ({
  id: "s", visual: "slicer", position: { x: 0, y: 0, ...kindFor(options.type ?? "list").size }, bindings: { field: bindings },
  slicer: { type: "list", ...options }, ...extra,
});
const FY = { field: "gifts.gift_date", grain: "fiscal_year" } as const;

describe("the fields of a slicer", () => {
  it("suit its type", () => {
    const suitable = (type: Parameters<typeof suits>[0]) => fields.filter((f) => suits(type, f)).map((f) => f.ref);
    expect(suitable("list")).toEqual(["donors.region", "donors.age", "gifts.gift_date"]);
    expect(suitable("between")).toEqual(["donors.age"]);
    expect(suitable("date")).toEqual(["gifts.gift_date"]);
  });

  it("are bound by the longest period for a date, and by each period in a hierarchy", () => {
    expect(bind("list", region)).toEqual(["donors.region"]);
    expect(bind("date", given)).toEqual(["gifts.gift_date"]);
    expect(bind("tiles", given)).toEqual([FY]);
    expect(bind("hierarchy", given)).toEqual([FY, { ...FY, grain: "fiscal_quarter" }, { ...FY, grain: "fiscal_month" }]);
    expect(bind("hierarchy", { ...given, grains: ["day", "month", "year"] })).toEqual([{ ...FY, grain: "year" }, { ...FY, grain: "month" }]);
    expect(bind("dropdown", { ...given, grains: ["week"] })).toEqual([{ ...FY, grain: "week" }]);
  });

  it("make a new slicer a date slicer when the first one chosen is a date", () => {
    const fresh = slicer({}, []);
    expect(withField(fresh, given, 12)).toMatchObject({ slicer: { type: "date" }, bindings: { field: ["gifts.gift_date"] }, position: kindFor("date").size });
    expect(withField(fresh, region, 12)).toMatchObject({ slicer: { type: "list" }, bindings: { field: ["donors.region"] } });
    // Once a type or a field has been chosen, it stays.
    expect(withField(slicer({ type: "dropdown" }, []), given, 12)).toMatchObject({ slicer: { type: "dropdown" }, bindings: { field: [FY] } });
    expect(withField(slicer(), given, 12)).toMatchObject({ slicer: { type: "list" }, bindings: { field: [FY] } });
  });

  it("take the default with them, and the slicer's own filters when the table changes", () => {
    const before = slicer({ default: ["VIC"] }, ["donors.region"], { filters: [{ field: "donors.active", op: "equals", values: [true] }] });
    expect(withLevels(before, ["donors.region"])).toEqual(before);
    const other = withLevels(before, ["donors.age"]);
    expect(other.slicer!.default).toBeUndefined();
    expect(other.filters).toEqual(before.filters);
    expect(withLevels(before, [FY]).filters).toBeUndefined();
  });
});

describe("another type of slicer", () => {
  const to = (item: Item, type: SlicerOptions["type"]) => withType(item, type, fields, 12);

  it("keeps the options it has too", () => {
    const list = slicer({ multi: false, search: true, selectAll: false, sort: "desc", showClear: false, scope: "dashboard", syncGroup: "g", default: ["VIC"] });
    expect(to(list, "dropdown").slicer).toEqual({ ...list.slicer, type: "dropdown" });
    expect(to(list, "tiles").slicer).toEqual({ type: "tiles", multi: false, sort: "desc", showClear: false, scope: "dashboard", syncGroup: "g", default: ["VIC"] });
    expect(to(list, "between").slicer).toEqual({ type: "between", showClear: false, scope: "dashboard", syncGroup: "g", default: undefined });
    expect(to(list, "list")).toBe(list);
    for (const { type } of SLICER_KINDS) expect(has(type, "multi")).toBe(!["between", "date"].includes(type));
  });

  it("keeps the field when it suits", () => {
    const bound = (item: Item) => item.bindings!.field;
    expect(bound(to(slicer(), "between"))).toEqual([]);
    expect(bound(to(slicer({}, ["donors.age"]), "between"))).toEqual(["donors.age"]);
    expect(bound(to(slicer({}, [FY]), "date"))).toEqual(["gifts.gift_date"]);
    expect(bound(to(slicer({ type: "date" }, ["gifts.gift_date"]), "list"))).toEqual([FY]);
    expect(bound(to(slicer({}, [FY]), "hierarchy"))).toHaveLength(3);
    const levels = slicer({ type: "hierarchy", default: [["VIC", "Melbourne"]] }, ["donors.region", "donors.city"]);
    expect(to(levels, "tiles")).toMatchObject({ bindings: { field: ["donors.region"] }, slicer: { default: undefined } });
    // Fields that are still being read do not lose what is bound.
    expect(bound(withType(slicer({}, [{ ...FY, grain: "month" }]), "tiles", [], 12))).toEqual([{ ...FY, grain: "month" }]);
  });

  it("gets that type's size, unless someone has set one", () => {
    expect(to(slicer(), "tiles").position).toEqual({ x: 0, y: 0, w: 6, h: 2 });
    expect(to(slicer({}, [], { position: { x: 9, y: 4, w: 3, h: 6 } }), "tiles").position).toEqual({ x: 9, y: 4, w: 3, h: 2 });
    expect(to(slicer({}, [], { position: { x: 0, y: 0, w: 4, h: 6 } }), "tiles").position).toEqual({ x: 0, y: 0, w: 4, h: 6 });
  });
});

describe("what a slicer starts with", () => {
  it("is what it shows of a selection", () => {
    expect(asDefault(slicer(), ["VIC", null])).toEqual(["VIC", null]);
    expect(asDefault(slicer(), { except: ["VIC"] })).toEqual({ except: ["VIC"] });
    for (const nothing of ["all", null, undefined, [], { except: [] }]) expect(asDefault(slicer(), nothing)).toBeUndefined();
    expect(asDefault(slicer({ type: "date", dateMode: "before" }), { from: "2026-01-01", to: "2026-06-30" })).toEqual({ to: "2026-06-30" });
    expect(asDefault(slicer({ type: "date", dateMode: "relative" }), { from: "2026-01-01" })).toBeUndefined();
    expect(asDefault(slicer({ type: "between" }), { min: 5, max: "x" })).toEqual({ min: 5 });
  });

  it("goes when the options no longer allow it", () => {
    expect(withOptions(slicer({ default: ["VIC", "NSW"] }), { multi: false }).slicer!.default).toBeUndefined();
    expect(withOptions(slicer({ default: { except: ["VIC"] } }), { multi: false }).slicer!.default).toBeUndefined();
    expect(withOptions(slicer({ default: ["VIC"] }), { multi: false }).slicer).toEqual({ type: "list", multi: false, default: ["VIC"] });
    const dates = slicer({ type: "date", default: { from: "2026-01-01", to: "2026-06-30" } }, ["gifts.gift_date"]);
    expect(withOptions(dates, { dateMode: "after" }).slicer!.default).toEqual({ from: "2026-01-01" });
    expect(withOptions(dates, { dateMode: "relative" }).slicer!.default).toBeUndefined();
  });
});

describe("the table a visual reads", () => {
  const bar = { roles: { category: { kind: "dimension", min: 1, max: 1 }, value: { kind: "measure", min: 1, max: 5 } } } as unknown as Manifest;
  const item = (bindings: Record<string, Binding[]>, dataset?: string): Item => ({ id: "v", visual: "bar", position: { x: 0, y: 0, w: 1, h: 1 }, bindings, dataset });

  it("is the one it names, or that of its measures, or of its first field", () => {
    expect(tableOf(item({ category: ["donors.region"], value: ["gifts.total"] }, "calls"), bar)).toBe("calls");
    expect(tableOf(item({ category: ["donors.region"], value: ["gifts.total"] }), bar)).toBe("gifts");
    expect(tableOf(item({ category: [{ field: "donors.joined", grain: "month" }] }), bar)).toBe("donors");
    expect(tableOf(item({}), undefined)).toBeUndefined();
  });
});
