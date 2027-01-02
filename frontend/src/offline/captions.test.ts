import { describe, expect, it } from "vitest";
import type { Item, Spec } from "../lib/dashboard";
import { Captions } from "./captions";

const about = {
  by: "Ann Lee", at: "2027-01-02T14:05+11:00", today: "2027-01-02", version: 3, opsis: "2.0.0", branding: { name: "Opsis" },
  calendar: { timezone: "Australia/Melbourne", weekStart: "monday", fiscalYearStartMonth: 7, fiscalYearLabel: "fy_end_year" },
} as const;
const item = (id: string, page?: string): Item => ({ id, visual: "bar", page, position: { x: 0, y: 0, w: 6, h: 4 } });
const items = [item("a", "one"), item("b", "one"), item("kept", "one"), item("text", "two"), item("text2", "two"), item("tags", "two")];
const spec: Spec = { specVersion: 2, title: "T", layout: { columns: 12, rowHeight: 40 }, pages: [{ id: "one", title: "1" }, { id: "two", title: "2" }], items };
const model = {
  spec,
  asAt: { a: "2027-01-01T19:30+00:00", b: "2026-12-31T22:00+00:00", kept: "2027-01-01T19:30+00:00" },
  still: { kept: "kept", text: "empty", text2: "formula", tags: "several" },
};
const view = (interactive: boolean) => ({ interactive, layout: "desktop", page: null, pages: "all" }) as const;
const captions = new Captions(about, view(true), model, (id) => id === "b" || id === "kept");
const EXPORTED = "Exported from Opsis by Ann Lee on 2 Jan 2027.";
const at = (text: string) => text.replace(/\s/g, " "); // the spaces in a date are not ordinary ones

describe("what an exported file says", () => {
  it("under a tile: who exported it, when, and how old its data is", () => {
    expect(at(captions.tile(items[0]!))).toBe(`${EXPORTED} Data as at 2 Jan 2027, 6:30 am.`);
    expect(at(captions.tile(items[3]!))).toBe(EXPORTED);
  });

  it("with each date on one line", () => {
    expect(captions.tile(items[0]!).split(" ").filter((word) => /\d/.test(word))).toEqual([
      "2\u00a0Jan\u00a02027.",
      "2\u00a0Jan\u00a02027,",
      expect.stringMatching(/^6:30[\u00a0\u202f]am\.$/),
    ]);
  });

  it("also what such a tile cannot do, and which numbers are close", () => {
    expect(captions.tile(items[1]!)).toContain("Numbers marked ≈ are within about 2%.");
    expect(captions.tile(items[2]!)).toMatch(/Kept as it was: filters and slicers do not change it\.$/);
    expect(captions.tile(items[4]!)).toMatch(/a file cannot work out its formula\.$/);
    expect(captions.tile(items[5]!)).toMatch(/a file cannot work out a many-to-many relationship\.$/);
  });

  it("nothing of that where nobody can choose anything: in a PDF or a picture", () => {
    const printed = new Captions(about, view(false), model, () => true);
    expect(at(printed.tile(items[2]!))).toBe(`${EXPORTED} Data as at 2 Jan 2027, 6:30 am.`);
  });

  it("under a page: the age of its oldest data", () => {
    expect(at(captions.page("one"))).toBe(`${EXPORTED} Data as at 1 Jan 2027, 9:00 am.`);
    expect(at(captions.page("two"))).toBe(EXPORTED);
  });
});
