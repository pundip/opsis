import { describe, expect, it } from "vitest";
import type { Item, PhoneOptions, Spec } from "./dashboard";
import { moveToPage, shareOn } from "./pages";
import { heightOf, isArranged, movePhone, onPhone, phoneHeight, resetPhone, rowsIn, setPhone } from "./phone";
import { slicersElsewhere } from "./slicers";

const at = (id: string, x: number, y: number, extra: Partial<Item> = {}): Item => ({ id, visual: "bar", position: { x, y, w: 3, h: 7 }, ...extra });
const slicer = (id: string, x: number, y: number, extra: Partial<Item> = {}): Item => ({
  ...at(id, x, y, extra), visual: "slicer", bindings: { field: ["donors.region"] }, slicer: { type: "list" },
});
const dashboard = (items: Item[], extra: Partial<Spec> = {}): Spec => ({ specVersion: 2, title: "T", layout: { columns: 12, rowHeight: 40 }, items, ...extra });
const ids = (items: Item[]) => items.map((item) => item.id).join(" ");
const shown = (spec: Spec, page?: string) => {
  const { slicers, tiles, hidden } = onPhone(spec, page);
  return [slicers, tiles, hidden].map(ids);
};
const phones = (spec: Spec) => Object.fromEntries(spec.items.filter((item) => item.phone).map((item) => [item.id, item.phone]));
const phone = (options: PhoneOptions) => ({ phone: options });

describe("what a phone shows", () => {
  it("stacks a page as it is read, with its slicers in the bar", () => {
    // Slicers down the left side, as many dashboards have them.
    const spec = dashboard([at("chart", 3, 0), slicer("s2", 0, 5), at("table", 3, 7), at("kpi", 9, 0), slicer("s1", 0, 0)]);
    expect(shown(spec)).toEqual(["s1 s2", "chart kpi table", ""]);
    expect(spec.items[0]!.id).toBe("chart"); // and sorts nothing in place
  });

  it("puts items with a place before the others, and leaves out what is hidden", () => {
    const spec = dashboard([
      at("a", 0, 0), at("b", 3, 0, phone({ order: 4 })), at("c", 6, 0, phone({ order: 1 })), at("d", 9, 0, phone({ hidden: true, order: 0 })),
      at("e", 0, 7, phone({ h: 3 })), slicer("s", 0, 14, phone({ hidden: true })),
    ]);
    expect(shown(spec)).toEqual(["", "c b a e", "d s"]);
  });

  it("shows the items of one page", () => {
    const pages = [{ id: "one", title: "One" }, { id: "two", title: "Two" }];
    const spec = dashboard([at("a", 0, 0, { page: "one" }), at("b", 0, 0, { page: "two" }), slicer("s", 0, 0, { page: "two" })], { pages });
    expect([shown(spec, "one"), shown(spec, "two")]).toEqual([["", "a", ""], ["s", "b", ""]]);
  });

  it("gives charts a height, and numbers and texts their own", () => {
    const high = (item: Item) => phoneHeight(item, 40);
    expect(high(at("a", 0, 0))).toBe(7 * 40 + 6 * 12);
    expect(high({ ...at("a", 0, 0), position: { x: 0, y: 0, w: 3, h: 20 } })).toBe(560);
    expect(high(at("a", 0, 0, phone({ h: 20 })))).toBe(20 * 40 + 19 * 12);
    expect(high(at("a", 0, 0, { visual: "kpi" }))).toBeUndefined();
    expect(high(at("a", 0, 0, { visual: "kpi", phone: { h: 2 } }))).toBe(92);
  });

  it("finds the rows closest to a height", () => {
    for (const rows of [1, 2, 7, 30]) expect(rowsIn(heightOf(rows, 40), 40)).toBe(rows);
    expect([5, 110, 125].map((height) => rowsIn(height, 40))).toEqual([1, 2, 3]);
  });

  it("says what a hidden slicer selects, as for one on another page", () => {
    const spec = dashboard([slicer("s", 0, 0, phone({ hidden: true })), slicer("t", 0, 5), at("a", 3, 0)]);
    expect(ids(slicersElsewhere(spec, undefined))).toBe("");
    expect(ids(slicersElsewhere(spec, undefined, true))).toBe("s");
    // Not when a slicer that shares its selection is there, or when all it filters is hidden too.
    const shared = dashboard(spec.items.map((item) => (item.slicer ? { ...item, slicer: { ...item.slicer, syncGroup: "g" } } : item)));
    expect(ids(slicersElsewhere(shared, undefined, true))).toBe("");
    const alone = setPhone(setPhone(spec, "a", { hidden: true }), "t", { hidden: true });
    expect(ids(slicersElsewhere(alone, undefined, true))).toBe("");
  });
});

describe("Phone layout", () => {
  const spec = dashboard([slicer("s", 0, 0), slicer("t", 0, 5), at("a", 3, 0), at("b", 6, 0), at("c", 9, 0), at("d", 3, 7)]);

  it("moves a tile among those shown, and gives every item a place", () => {
    const moved = movePhone(spec, undefined, "d", 0);
    expect(shown(moved)).toEqual(["s t", "d a b c", ""]);
    expect(phones(moved)).toEqual({ s: { order: 0 }, d: { order: 1 }, a: { order: 2 }, b: { order: 3 }, c: { order: 4 }, t: { order: 5 } });
    expect(shown(movePhone(moved, undefined, "d", 2))).toEqual(["s t", "a b d c", ""]);
    expect(shown(movePhone(moved, undefined, "t", 0))).toEqual(["t s", "d a b c", ""]);
    // What is added later comes last.
    expect(shown({ ...moved, items: [...moved.items, at("new", 0, 0)] })[1]).toBe("d a b c new");
  });

  it("leaves everything as it is when there is nowhere to go", () => {
    for (const [id, to] of [["a", -1], ["a", 4], ["a", 0], ["s", 2], ["gone", 0]] as const) expect(movePhone(spec, undefined, id, to)).toBe(spec);
    const hidden = setPhone(spec, "b", { hidden: true });
    expect(movePhone(hidden, undefined, "b", 0)).toBe(hidden);
  });

  it("brings a hidden tile back to its place", () => {
    const without = setPhone(movePhone(spec, undefined, "d", 1), "b", { hidden: true });
    expect(shown(without)).toEqual(["s t", "a d c", "b"]);
    const moved = movePhone(without, undefined, "c", 0);
    expect(shown(moved)).toEqual(["s t", "c a d", "b"]);
    expect(shown(setPhone(moved, "b", { hidden: false }))[1]).toBe("c a d b");
  });

  it("keeps only what is set, and can be reset", () => {
    const set = setPhone(setPhone(spec, "a", { h: 5 }), "a", { hidden: true });
    expect(phones(set)).toEqual({ a: { h: 5, hidden: true } });
    expect(JSON.stringify(setPhone(setPhone(set, "a", { hidden: false }), "a", { h: undefined }))).toBe(JSON.stringify(spec));
    expect([isArranged(spec, undefined), isArranged(set, undefined), isArranged(resetPhone(set, undefined), undefined)]).toEqual([false, true, false]);
    expect(resetPhone(set, undefined).items[3]).toBe(set.items[3]);
  });

  it("is for one page", () => {
    const pages = [{ id: "one", title: "One" }, { id: "two", title: "Two" }];
    const on = (page: string) => (item: Item) => ({ ...item, page });
    const both = dashboard([...spec.items.map(on("one")), at("z", 0, 0, { page: "two", phone: { order: 3 } })], { pages });
    const moved = movePhone(both, "one", "d", 0);
    expect(phones(moved).z).toEqual({ order: 3 });
    expect(phones(resetPhone(moved, "one"))).toEqual({ z: { order: 3 } });
    // On another page an item has no place yet. That it is hidden, and its height, stay.
    const arranged = setPhone(setPhone(moved, "a", { h: 4 }), "s", { hidden: true });
    expect(JSON.parse(JSON.stringify(phones(moveToPage(arranged, "a", "two")).a))).toEqual({ h: 4 });
    expect(JSON.parse(JSON.stringify(shareOn(arranged, "s", "two").items.at(-1)!.phone))).toEqual({ hidden: true });
  });
});
