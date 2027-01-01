import { describe, expect, it } from "vitest";
import { EMPTY_STATE, type Item, type SlicerOptions, type Spec, type ViewState } from "./dashboard";
import { reactionOf, relevantState, selectionKey, withinReach } from "./interactions";

const at = { x: 0, y: 0, w: 3, h: 3 };
const visual = (id: string, page?: string): Item => ({ id, visual: "bar", position: at, ...(page ? { page } : {}) });
const slicer = (id: string, options: Partial<SlicerOptions> = {}, page?: string): Item => ({
  ...visual(id, page), visual: "slicer", bindings: { field: ["donors.region"] }, slicer: { type: "list", ...options },
});
const dashboard = (items: Item[], extra: Partial<Spec> = {}): Spec => ({
  specVersion: 2, title: "T", layout: { columns: 12, rowHeight: 40 }, items, ...extra,
});
const click = (source: string) => ({ field: "gifts.fund", values: ["Arts"], source, label: "Arts" });

describe("reach", () => {
  it("is the page of a visual, and the scope of a slicer", () => {
    const targets = [visual("a", "one"), visual("b", "two"), visual("c", "three")];
    const reached = (source: Item) => targets.filter((target) => withinReach(source, target)).map((target) => target.id);
    expect(reached(visual("v", "two"))).toEqual(["b"]);
    expect(reached(slicer("s", {}, "one"))).toEqual(["a"]);
    expect(reached(slicer("s", { scope: "page" }, "three"))).toEqual(["c"]);
    expect(reached(slicer("s", { scope: "dashboard" }, "one"))).toEqual(["a", "b", "c"]);
    expect(reached(slicer("s", { scope: { pages: ["two", "three"] } }, "one"))).toEqual(["b", "c"]);
    expect(withinReach(targets[0]!, targets[0]!)).toBe(false);
    expect(withinReach(visual("x"), visual("y"))).toBe(true); // a dashboard without pages
  });

  it("filters unless Edit interactions says otherwise", () => {
    const spec = dashboard([], { interactions: { matrix: { s: { a: "none", b: "highlight" } } } });
    expect(["a", "b", "c"].map((target) => reactionOf(spec, "s", target))).toEqual(["none", "highlight", "filter"]);
    expect(reactionOf(dashboard([]), "s", "a")).toBe("filter");
  });
});

describe("the part of the view state an item is asked for with", () => {
  const spec = dashboard(
    [
      slicer("s", {}, "one"), slicer("everywhere", { scope: "dashboard", syncGroup: "g" }, "two"), slicer("off", {}, "one"),
      visual("a", "one"), visual("b", "one"), visual("c", "two"),
    ],
    {
      pages: [{ id: "one", title: "One" }, { id: "two", title: "Two" }],
      filters: [{ id: "f", type: "search", field: "donors.name" }, { id: "only_b", type: "search", field: "donors.name", targets: ["b"] }],
      interactions: { crossFilter: true, matrix: { off: { a: "none" }, b: { a: "none" } } },
    },
  );
  const state: ViewState = {
    filters: { f: "x", only_b: "y" },
    slicers: { s: ["VIC"], g: ["NSW"], off: ["QLD"], unknown: ["?"] },
    cross: [click("a"), click("b"), click("c"), click("long gone")],
    grains: { a: "year", b: "month" },
    page: "one",
  };
  const asked = (id: string) => relevantState(spec, spec.items.find((item) => item.id === id)!, state);
  const sources = (id: string) => asked(id).cross.map((c) => c.source);

  it("has only what can change it", () => {
    expect(asked("a")).toEqual({
      filters: { f: "x" },
      slicers: { s: ["VIC"], g: ["NSW"] },
      cross: [{ field: "gifts.fund", values: ["Arts"], source: "long gone" }],
      grains: { a: "year" },
    });
    expect(asked("b").filters).toEqual({ f: "x", only_b: "y" });
    expect(Object.keys(asked("b").slicers)).toEqual(["s", "g", "off"]);
    expect(sources("b")).toEqual(["a", "long gone"]);
    expect(Object.keys(asked("c").slicers)).toEqual(["g"]);
  });

  it("leaves a slicer its own selection and selections in visuals out", () => {
    expect(asked("s").slicers).toEqual({ g: ["NSW"], off: ["QLD"] });
    expect(asked("s").cross).toEqual([]);
    expect(Object.keys(asked("everywhere").slicers)).toEqual([]);
    const group = dashboard([slicer("x", { syncGroup: "g" }), slicer("y", { syncGroup: "g" })]);
    expect(group.items.map(selectionKey)).toEqual(["g", "g"]);
    expect(relevantState(group, group.items[0]!, { ...EMPTY_STATE, slicers: { g: ["VIC"] } }).slicers).toEqual({});
  });
});
