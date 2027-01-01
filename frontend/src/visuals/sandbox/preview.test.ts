import { describe, expect, it } from "vitest";
import type { Manifest } from "../../lib/dashboard";
import { isMeasure, sampleOf, selectableFields, withElsewhere } from "./preview";

const manifest = {
  roles: {
    category: { kind: "dimension", min: 1, max: 2 },
    value: { kind: "measure", min: 1, max: 1 },
    detail: { kind: "any", min: 0, max: 3 },
  },
} as unknown as Manifest;
const data = sampleOf({
  fields: [
    { name: "gifts.fund", label: "Fund", type: "string", role: "category" },
    { name: "gifts.month", label: "Month", type: "date", role: "category", grain: "month" },
    { name: "gifts.total", label: "Total", type: "decimal", role: "value" },
    { name: "gifts.fund", label: "Fund", type: "string", role: "detail" },
    { name: "gifts.count", label: "Gifts", type: "integer", role: "detail" },
  ],
  columns: [["Library", "Sport", "Library"], ["2026-01-01", "2026-01-01", "2026-02-01"], [10, 20, null], ["Library", "Sport", "Library"], [1, 2, 3]],
});

describe("the playground's stand-ins", () => {
  it("fills in what sample data may leave out", () => {
    expect(data).toMatchObject({ rowCount: 3, truncated: false, highlight: null });
    expect(sampleOf({ fields: [], columns: [] }).rowCount).toBe(0);
  });

  it("knows measures, and the fields a value can be selected of", () => {
    expect(data.fields.map((field) => isMeasure(manifest, field))).toEqual([false, false, true, false, true]);
    expect(selectableFields(manifest, data).map(({ name }) => name)).toEqual(["gifts.fund"]);
  });

  it("filters the rows by a value selected elsewhere", () => {
    const shown = withElsewhere(manifest, data, { does: "filter", of: { field: "gifts.fund", value: "Library" } });
    expect(shown.columns).toEqual([["Library", "Library"], ["2026-01-01", "2026-02-01"], [10, null], ["Library", "Library"], [1, 3]]);
    expect(shown).toMatchObject({ rowCount: 2, highlight: null });
    expect(withElsewhere(manifest, data, null)).toBe(data);
  });

  it("highlights the rows that have the value, or a part of every row", () => {
    const one = withElsewhere(manifest, data, { does: "highlight", of: { field: "gifts.fund", value: "Library" } });
    expect(one.columns).toBe(data.columns);
    expect(one.highlight).toEqual([data.columns[0], data.columns[1], [10, null, null], data.columns[3], [1, null, 3]]);
    const part = withElsewhere(manifest, data, { does: "highlight", of: null });
    expect(part.highlight![2]).toEqual([4, 8, null]);
    expect(withElsewhere(manifest, data, { does: "filter", of: null }).columns[2]).toEqual([4, 8, null]);
  });
});
