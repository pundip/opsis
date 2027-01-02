import { describe, expect, it } from "vitest";
import { fileNameIn } from "./api";
import { EMPTY_STATE, type Item, type Spec } from "./dashboard";
import { type Estimate, partsOf, sizeText } from "./exports";

const calendar = { timezone: "Australia/Melbourne", fiscalYearStartMonth: 7, fiscalYearLabel: "fy_end_year", weekStart: "monday" } as const;
const visual = (id: string, extra: Partial<Item> = {}): Item => ({ id, visual: "bar", title: id.toUpperCase(), position: { x: 0, y: 0, w: 6, h: 4 }, ...extra });
const slicer = (id: string, syncGroup?: string): Item => ({ ...visual(id), visual: "slicer", title: "Region", bindings: { field: ["donors.region"] }, slicer: { type: "list", syncGroup } });
const spec: Spec = {
  specVersion: 2, title: "T", layout: { columns: 12, rowHeight: 40 },
  filters: [{ id: "when", type: "dateRange", field: "gifts.gift_date", label: "When", default: { relative: "last_12_months" } }, { id: "fund", type: "multiSelect", field: "gifts.fund" }],
  items: [visual("a"), visual("b"), visual("text", { visual: "text" }), slicer("s1", "both"), slicer("s2", "both")],
};
const why = (kind: "own" | "control" | "slicer" | "item", id = "") => ({ kind, id });
const part = (kind: "tile" | "slicer" | "control", id: string, bytes: number, fields: Estimate["parts"][number]["fields"] = [], still: string | null = null) =>
  ({ kind, id, still, bytes, rows: 10, more: false, fields });
const estimate: Estimate = {
  bytes: 1_300_000, capBytes: 25_000_000, over: false, rows: 20, approximate: [], rlsBypassed: false,
  parts: [
    part("tile", "b", 9000, [
      { field: "gifts.donor_name", values: 1200, for: [why("own")] },
      { field: "gifts.gift_date", values: 365, for: [why("control", "when")] },
      { field: "donors.region", values: 8, for: [why("slicer", "s1"), why("slicer", "s2"), why("item", "a")] },
      { field: "gifts.fund", values: 1, for: [why("control", "fund")] },
    ]),
    part("tile", "a", 400, [{ field: "donors.region", values: 8, for: [why("own"), why("slicer", "s2")] }]),
    part("slicer", "s1", 300, [{ field: "gifts.gift_date", values: 400, for: [why("control", "when")] }]),
    part("slicer", "s2", 200),
    part("tile", "text", 0, [], "empty"),
  ],
};
const found = partsOf(estimate, spec, { ...EMPTY_STATE, slicers: { both: ["VIC"] } }, calendar, (item) => item.title!);

describe("what can be kept as it is now", () => {
  it("is each tile with data, largest first, with what makes it large", () => {
    expect(found.tiles.map((line) => [line.list, line.key, line.name, line.bytes])).toEqual([["items", "b", "B", 9000], ["items", "a", "A", 400]]);
    expect(found.tiles[0]!.note).toBe("Donor name: 1,200 values. Gift date: 365 values, for When. Region: 8 values, for Region and A.");
    expect(found.tiles[1]!.note).toBe("Region: 8 values.");
  });

  it("is each filter, and each selection of slicers once, with what is chosen now", () => {
    expect(found.choices.map((line) => [line.list, line.key, line.name, line.now, line.bytes])).toEqual([
      ["filters", "when", "When", "Last 12 months", 0],
      ["filters", "fund", "Fund", "All", 0],
      ["slicers", "both", "Region", "VIC", 500],
    ]);
    expect(found.choices.map((line) => line.note)).toEqual([
      "Adds up to 400 values to 2 parts of the file.",
      "Adds up to 1 value to one part of the file.",
      "Adds up to 8 values to 2 parts of the file.",
    ]);
  });

  it("stays in the list once it is kept", () => {
    const kept = { ...estimate, parts: [part("tile", "b", 0, [], "kept"), part("tile", "a", 0, [], "error")] };
    expect(partsOf(kept, spec, EMPTY_STATE, calendar, (item) => item.id).tiles.map((line) => line.key)).toEqual(["b"]);
  });
});

describe("a file", () => {
  it("has a size in the megabytes of the cap", () => {
    expect([sizeText(0), sizeText(1), sizeText(999_000), sizeText(1_000_000), sizeText(25_000_000)]).toEqual(["0 KB", "1 KB", "999 KB", "1.0 MB", "25.0 MB"]);
  });

  it("has the name the server gives it", () => {
    expect(fileNameIn(`attachment; filename="Gaben 2027-01-02.html"; filename*=UTF-8''%C3%9Cber%20Gaben%202027-01-02.html`)).toBe("Über Gaben 2027-01-02.html");
    expect(fileNameIn('attachment; filename="a b.pdf"')).toBe("a b.pdf");
    expect([fileNameIn(null), fileNameIn("attachment")]).toEqual([null, null]);
  });
});
