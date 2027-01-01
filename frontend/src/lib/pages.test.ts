import { describe, expect, it } from "vitest";
import type { Item, SlicerOptions, Spec } from "./dashboard";
import {
  addPage,
  currentPage,
  itemsOn,
  movePage,
  moveToPage,
  placeFor,
  removeItems,
  removePage,
  renamePage,
  setReaction,
  shareOn,
  sharing,
  updateItem,
  usedIds,
} from "./pages";

const visualOf: Parameters<typeof removeItems>[2] = ({ visual }) =>
  ({ bar: { capabilities: ["crossFilter" as const, "highlight" as const] }, line: { capabilities: ["crossFilter" as const] } })[visual];
const visual = (id: string, page?: string, extra: Partial<Item> = {}): Item => ({
  id, visual: "bar", position: { x: 0, y: 0, w: 6, h: 4 }, ...(page ? { page } : {}), ...extra,
});
const slicer = (id: string, options: Partial<SlicerOptions> = {}, page?: string): Item => ({
  ...visual(id, page), visual: "slicer", position: { x: 0, y: 0, w: 3, h: 6 }, bindings: { field: ["donors.region"] }, slicer: { type: "list", ...options },
});
const dashboard = (items: Item[], extra: Partial<Spec> = {}): Spec => ({
  specVersion: 2, title: "T", layout: { columns: 12, rowHeight: 40 }, items, ...extra,
});
const two = [{ id: "one", title: "One" }, { id: "two", title: "Two" }];
const ids = (items: Item[]) => items.map((item) => item.id);
const find = (spec: Spec, id: string) => spec.items.find((item) => item.id === id)!;

describe("pages", () => {
  it("shows the page chosen, or the first", () => {
    const spec = dashboard([visual("a", "one"), visual("b", "two")], { pages: two });
    expect([undefined, "two", "gone"].map((page) => currentPage(spec, { page })?.id)).toEqual(["one", "two", "one"]);
    expect(ids(itemsOn(spec, "two"))).toEqual(["b"]);
    const plain = dashboard([visual("a")]);
    expect(currentPage(plain, { page: "one" })).toBeUndefined();
    expect(ids(itemsOn(plain, undefined))).toEqual(["a"]);
  });

  it("makes page 1 of what was there when the first page is added", () => {
    const { spec, id } = addPage(dashboard([visual("a"), visual("p_1")], { filters: [{ id: "p_3", type: "search", field: "a.b" }] }));
    expect(spec.pages).toEqual([{ id: "p_2", title: "Page 1" }, { id: "p_4", title: "Page 2" }]);
    expect(id).toBe("p_4");
    expect(spec.items.map((item) => item.page)).toEqual(["p_2", "p_2"]);
    const next = addPage(renamePage(spec, "p_4", "Page 3"));
    expect(next.spec.pages!.map((page) => page.title)).toEqual(["Page 1", "Page 3", "Page 4"]);
    expect(next.spec.items).toBe(spec.items);
  });

  it("moves and removes pages", () => {
    const pages = [...two, { id: "three", title: "Three" }];
    const order = (spec: Spec) => ids(spec.pages as unknown as Item[]);
    const spec = dashboard(
      [
        visual("a", "one"), visual("b", "two"), slicer("s", { scope: { pages: ["two"] } }, "one"), slicer("t", { scope: { pages: ["one", "two"] } }, "one"),
      ],
      {
        pages,
        filters: [{ id: "f", type: "search", field: "x.y", targets: ["a", "b"] }],
        interactions: { crossFilter: true, matrix: { b: { a: "none" }, s: { b: "none", a: "highlight" } } },
      },
    );
    expect(order(movePage(spec, "two", -1))).toEqual(["two", "one", "three"]);
    expect(order(movePage(spec, "two", 1))).toEqual(["one", "three", "two"]);
    expect(movePage(spec, "one", -1)).toBe(spec);
    const less = removePage(spec, "two", visualOf);
    expect(order(less)).toEqual(["one", "three"]);
    expect(ids(less.items)).toEqual(["a", "s", "t"]);
    expect(less.filters![0]!.targets).toEqual(["a"]);
    expect(less.interactions).toEqual({ crossFilter: true, matrix: { s: { a: "highlight" } } });
    expect(less.items.map((item) => item.slicer?.scope)).toEqual([undefined, undefined, { pages: ["one"] }]);
    const last = dashboard([visual("a", "one")], { pages: [two[0]!] });
    expect(removePage(last, "one", visualOf)).toBe(last);
  });
});

describe("items", () => {
  it("go beside the last one when there is room, or else below", () => {
    const spec = dashboard([visual("a", "one"), visual("b", "two", { position: { x: 0, y: 3, w: 9, h: 2 } })], { pages: two });
    expect(placeFor(spec, "one", { w: 6, h: 5 })).toEqual({ x: 6, y: 0, w: 6, h: 5 });
    expect(placeFor(spec, "two", { w: 6, h: 5 })).toEqual({ x: 0, y: 5, w: 6, h: 5 });
    expect(placeFor(dashboard([]), undefined, { w: 24, h: 5 })).toEqual({ x: 0, y: 0, w: 12, h: 5 });
    // Not over an item that was moved there.
    const moved = dashboard([visual("a", undefined, { position: { x: 6, y: 1, w: 6, h: 4 } }), visual("b")]);
    expect(placeFor(moved, undefined, { w: 6, h: 2 })).toEqual({ x: 0, y: 5, w: 6, h: 2 });
  });

  it("are removed with everything that names them", () => {
    const spec = dashboard([visual("a"), visual("b"), visual("c")], {
      filters: [{ id: "f", type: "search", field: "x.y", targets: ["a"] }, { id: "g", type: "search", field: "x.y" }],
      interactions: { matrix: { a: { b: "none" }, b: { a: "none", c: "none" }, c: { a: "none" } } },
    });
    const less = removeItems(spec, ["a"], visualOf);
    expect(less.filters).toEqual([{ id: "f", type: "search", field: "x.y", targets: [] }, { id: "g", type: "search", field: "x.y" }]);
    expect(less.interactions!.matrix).toEqual({ b: { c: "none" } });
    expect(removeItems(less, ["c"], visualOf).interactions!.matrix).toBeUndefined();
  });

  it("move to the bottom of another page", () => {
    const spec = dashboard([visual("a", "one", { position: { x: 6, y: 2, w: 6, h: 4 } }), visual("b", "two")], { pages: two });
    expect(find(moveToPage(spec, "a", "two"), "a")).toMatchObject({ page: "two", position: { x: 0, y: 4, w: 6, h: 4 } });
    expect(moveToPage(spec, "a", "one").items).toEqual(spec.items);
  });

  it("lose reactions they can no longer have when they become another visual", () => {
    const spec = dashboard([visual("a"), visual("b"), slicer("s")], {
      interactions: { matrix: { a: { b: "highlight" }, b: { a: "none" }, s: { a: "highlight", b: "none" } } },
    });
    expect(updateItem(spec, { ...find(spec, "a"), visual: "line" }, visualOf).interactions!.matrix).toEqual({
      a: { b: "highlight" }, b: { a: "none" }, s: { b: "none" },
    });
    expect(updateItem(spec, { ...find(spec, "a"), visual: "kpi" }, visualOf).interactions!.matrix).toEqual({ b: { a: "none" }, s: { b: "none" } });
  });
});

describe("slicers that share a selection", () => {
  const start = dashboard([slicer("s", { default: ["VIC"] }, "one"), visual("a", "one"), visual("b", "two")], {
    pages: two, interactions: { matrix: { s: { b: "none" } } },
  });
  const shared = shareOn(start, "s", "two");

  it("are copies on other pages, with the same reactions", () => {
    const copy = shared.items.at(-1)!;
    expect(copy).toMatchObject({ id: "s_1", page: "two", position: { x: 0, y: 4, w: 3, h: 6 }, slicer: { syncGroup: "s", default: ["VIC"] } });
    expect(find(shared, "s").slicer!.syncGroup).toBe("s");
    expect(shared.interactions!.matrix).toEqual({ s: { b: "none" }, s_1: { b: "none" } });
    expect(ids(sharing(shared, copy))).toEqual(["s", "s_1"]);
    expect(shareOn(shared, "s", "two")).toBe(shared); // there is one already
    expect(shareOn(shared, "a", "two")).toBe(shared); // not a slicer
    expect(usedIds(shared)).toContain("s");
  });

  it("change together where they have to", () => {
    const first = find(shared, "s");
    const field = { field: ["gifts.fund"] };
    const other = updateItem(shared, { ...first, title: "Fund", bindings: field, slicer: { ...first.slicer!, type: "tiles", multi: false, default: undefined } }, visualOf);
    const copy = find(other, "s_1");
    expect(copy).toMatchObject({ bindings: field, slicer: { type: "list", multi: false, syncGroup: "s" } }); // a list can share with tiles
    expect(copy.slicer!.default).toBeUndefined();
    expect(copy.title).toBeUndefined();
    const ranged = updateItem(other, { ...find(other, "s"), slicer: { type: "between", syncGroup: "s", default: { min: 5 } } }, visualOf);
    expect(find(ranged, "s_1").slicer).toMatchObject({ type: "between", default: { min: 5 } });
    const dates = updateItem(ranged, { ...find(ranged, "s"), slicer: { type: "date", dateMode: "after", syncGroup: "s" } }, visualOf);
    expect(find(dates, "s_1").slicer).toMatchObject({ type: "date", dateMode: "after" });
  });

  it("are a slicer of its own again when the others are gone", () => {
    expect(find(removeItems(shared, ["s_1"], visualOf), "s").slicer!.syncGroup).toBeUndefined();
    // The copy keeps the name its selection has in links.
    expect(find(removeItems(shared, ["s"], visualOf), "s_1").slicer!.syncGroup).toBe("s");
    expect(ids(removePage(shared, "two", visualOf).items)).toEqual(["s", "a"]);
  });
});

describe("Edit interactions", () => {
  it("says what a pair does, for every slicer that shares the selection", () => {
    const spec = shareOn(dashboard([slicer("s", { scope: "dashboard" }, "one"), visual("a", "one"), visual("b", "two")], { pages: two }), "s", "two");
    const none = setReaction(spec, "s_1", "b", "none");
    expect(none.interactions!.matrix).toEqual({ s: { b: "none" }, s_1: { b: "none" } });
    const both = setReaction(none, "s", "a", "highlight");
    expect(both.interactions!.matrix).toEqual({ s: { b: "none", a: "highlight" }, s_1: { b: "none", a: "highlight" } });
    expect(setReaction(none, "s", "b", "filter").interactions!.matrix).toBeUndefined();
    expect(setReaction(spec, "a", "b", "none").interactions!.matrix).toEqual({ a: { b: "none" } });
    expect(setReaction(spec, "gone", "b", "none")).toBe(spec);
  });
});
