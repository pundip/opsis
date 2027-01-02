import { describe, expect, it } from "vitest";
import type { Dataset } from "./data";
import {
  changeOf, columnChangeText, draftOf, keepChoices, keepText, loadText, suggestedKeep, usesText,
} from "./datasets";

const dataset = {
  id: "1", name: "gifts", label: "Gifts", stream: "public.gifts", connectorId: "postgres",
  columns: null, refreshMode: "merge", cursorField: "updated_at", primaryKey: ["id"],
  removeDeleted: false,
} as unknown as Dataset;

describe("raw data", () => {
  it("says how much is kept, by how the table is loaded", () => {
    expect(keepText("full", 1)).toBe("Keep the newest load");
    expect(keepText("full", 3)).toBe("Keep the 3 newest loads");
    expect(keepText("merge", 1)).toBe("Keep every load since the last full one");
    expect([keepText("full", 0), keepText("append", 0)]).toEqual(["Keep none", "Keep none"]);
  });

  it("offers a few amounts, the one that is set among them", () => {
    expect(keepChoices("full", 3).map((c) => c.value)).toEqual([0, 1, 3, 10, -1]);
    expect(keepChoices("full", 7).map((c) => c.value)).toEqual([0, 1, 3, 7, 10, -1]);
    expect(keepChoices("append", 3).map((c) => c.value)).toEqual([0, 1, 3, -1]);
    for (const mode of ["full", "append", "merge"] as const) {
      const suggested = keepChoices(mode, 0).filter((c) => c.label.endsWith("(suggested)"));
      expect(suggested.map((c) => c.value)).toEqual([suggestedKeep(mode)]);
    }
  });
});

describe("changing a dataset", () => {
  it("sends only what differs", () => {
    const draft = draftOf(dataset);
    expect(changeOf(dataset, draft)).toEqual({});
    expect(changeOf(dataset, { ...draft, label: " Gifts " })).toEqual({});
    expect(changeOf(dataset, { ...draft, label: "Giving" })).toEqual({ label: "Giving" });
    expect(changeOf(dataset, { ...draft, columns: ["id", "amount"] })).toEqual({ columns: ["id", "amount"] });
  });

  it("has a cursor and a key only where the way of loading needs them", () => {
    const draft = draftOf(dataset);
    expect(changeOf(dataset, { ...draft, refreshMode: "full" })).toEqual({ refreshMode: "full", cursorField: null, primaryKey: [] });
    expect(changeOf(dataset, { ...draft, refreshMode: "append" })).toEqual({ refreshMode: "append", primaryKey: [] });
    expect(changeOf(dataset, { ...draft, stream: "public.pledges", primaryKey: ["no"] })).toEqual({ stream: "public.pledges", primaryKey: ["no"] });
    const full = { ...dataset, refreshMode: "full", cursorField: null, primaryKey: [] } as unknown as Dataset;
    expect(changeOf(full, { ...draft })).toEqual({ refreshMode: "merge", cursorField: "updated_at", primaryKey: ["id"] });
  });

  it("removes deleted rows only of a table that is merged", () => {
    const removing = { ...dataset, removeDeleted: true } as Dataset;
    expect(changeOf(dataset, { ...draftOf(dataset), removeDeleted: true })).toEqual({ removeDeleted: true });
    expect(changeOf(removing, draftOf(removing))).toEqual({});
    expect(changeOf(removing, { ...draftOf(removing), refreshMode: "append" })).toEqual({
      refreshMode: "append", primaryKey: [], removeDeleted: false,
    });
  });

  it("takes the order of columns for nothing", () => {
    const some = { ...dataset, columns: ["id", "amount"] } as Dataset;
    expect(changeOf(some, { ...draftOf(some), columns: ["amount", "id"] })).toEqual({});
    expect(changeOf(some, { ...draftOf(some), columns: null })).toEqual({ columns: null });
    const two = { ...dataset, primaryKey: ["id", "year"] } as Dataset;
    expect(changeOf(two, { ...draftOf(two), primaryKey: ["year", "id"] })).toEqual({});
  });
});

describe("what uses a column", () => {
  it("names each use, and only counts what somebody may not see", () => {
    const transform = { kind: "transform", name: "Clean gifts", id: "t" } as const;
    const rule = { kind: "rule", name: "row-level security" } as const;
    expect(usesText({ uses: [], hidden: 0 })).toBe("");
    expect(usesText({ uses: [rule], hidden: 0 })).toBe("row-level security");
    expect(usesText({ uses: [{ kind: "measure", name: "Total" }], hidden: 0 })).toBe("the measure Total");
    expect(usesText({ uses: [rule, transform], hidden: 2 })).toBe(
      "row-level security, the transform Clean gifts and 2 more that you may not see",
    );
    expect(usesText({ uses: [], hidden: 1 })).toBe("1 that you may not see");
  });
});

describe("what a load did", () => {
  it("says what changed with the columns", () => {
    const at = "2027-01-03T00:00:00Z";
    expect(columnChangeText({ at, new: ["city", "fund"], gone: [], types: [] })).toBe("New: city and fund.");
    expect(columnChangeText({ at, new: [], gone: ["ratio"], types: [
      { name: "amount", from: "integer", to: "float" }, { name: "code", from: "integer", to: "string" },
    ] })).toBe(
      "Not in the source any more: ratio. Another type: amount (whole number, now number) and code (whole number, now text).",
    );
  });

  it("counts the rows that were deleted", () => {
    expect(loadText({ starts: true, goneRows: 0 })).toBe("Replaced the table");
    expect(loadText({ starts: false, goneRows: 0 })).toBe("Added to it");
    expect(loadText({ starts: false, goneRows: 1 })).toBe("Added to it, and 1 deleted row went");
    expect(loadText({ starts: false, goneRows: 1200 })).toBe("Added to it, and 1,200 deleted rows went");
  });
});
