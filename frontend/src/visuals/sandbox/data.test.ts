import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import type { ItemData, Manifest } from "../../lib/dashboard";
import { validateAgainst } from "../../lib/schemaValidator";
import { resolveTheme } from "../../lib/theme";
import { fullConfig, missingRoles, selectable, themeFor, visualData } from "./data";

const schema = JSON.parse(readFileSync(new URL("../../../../spec/visual-data.schema.json", import.meta.url), "utf8")) as object;
const manifest = {
  id: "test",
  roles: {
    date: { kind: "dimension", min: 1, max: 1, label: "Date" },
    high: { kind: "measure", min: 1, max: 1 },
    low: { kind: "measure", min: 1, max: 1, label: "Lowest" },
    detail: { kind: "any", min: 0, max: 5 },
  },
  configSchema: { type: "object", properties: { colour: { default: "#ff0000" }, lines: { default: [20] }, note: {} } },
} as unknown as Manifest;
const column = (name: string, type: string, role: "dimension" | "measure" | "time", extra = {}) => ({ name, label: null, type, role, format: null, grain: null, ...extra });
const bindings = { low: ["p.low"], high: ["p.high"], date: [{ field: "p.day", grain: "month" as const }], detail: ["p.shop", "p.high"] };
const data = {
  itemId: "v",
  columns: [
    column("p.day", "date", "time", { label: "Day", grain: "month" }),
    column("p.shop", "string", "dimension"),
    column("p.high", "decimal", "measure", { format: "currency_aud" }),
    column("p.low", "weird", "measure"),
  ],
  rows: [["2026-01-01", "A", 4, 1], ["2026-02-01", null, 5, 2]],
  rowCount: 2,
  truncated: true,
  rlsBypassed: false,
} as unknown as ItemData;

describe("visualData", () => {
  it("has an entry and a column for each field of each role, in the manifest's order", () => {
    const made = visualData(manifest, { bindings }, data);
    expect(made.fields).toEqual([
      { name: "p.day", label: "Day", type: "date", role: "date", grain: "month" },
      { name: "p.high", label: "p.high", type: "decimal", role: "high", format: "currency_aud" },
      { name: "p.low", label: "p.low", type: "string", role: "low" },
      { name: "p.shop", label: "p.shop", type: "string", role: "detail" },
      { name: "p.high", label: "p.high", type: "decimal", role: "detail", format: "currency_aud" },
    ]);
    expect(made.columns).toEqual([["2026-01-01", "2026-02-01"], [4, 5], [1, 2], ["A", null], [4, 5]]);
    expect(made).toMatchObject({ rowCount: 2, truncated: true, highlight: null });
    expect(validateAgainst(schema, made)).toEqual([]);
  });

  it("gives each row its own part of a highlight", () => {
    const made = visualData(manifest, { bindings }, { ...data, highlight: { rows: [["2026-02-01", null, 3, 2]], truncated: false } });
    expect(made.highlight).toEqual([["2026-01-01", "2026-02-01"], [null, 3], [null, 2], ["A", null], [null, 3]]);
    expect(validateAgainst(schema, made)).toEqual([]);
  });

  it("knows what is missing, also when the rows are still those of other fields", () => {
    expect(missingRoles(manifest, visualData(manifest, { bindings }, data))).toEqual([]);
    expect(missingRoles(manifest, visualData(manifest, { bindings: { ...bindings, low: ["p.close"], high: [] } }, data))).toEqual(["high", "Lowest"]);
    const none = visualData({ ...manifest, roles: {} }, {}, { itemId: "v", empty: true } as ItemData);
    expect(none).toEqual({ fields: [], columns: [], rowCount: 0, truncated: false, highlight: null });
  });
});

it("lets values be selected of dimensions, not of a date shown by period", () => {
  expect(selectable(data.columns)).toEqual(["p.shop"]);
});

it("gives every option a value, and leaves out those the visual does not have", () => {
  expect(fullConfig(manifest, { colour: "#00ff00", old: 1 })).toEqual({ colour: "#00ff00", lines: [20] });
  expect(fullConfig(manifest, undefined)).toEqual({ colour: "#ff0000", lines: [20] });
});

it("says the mode beside the colours", () => {
  const { mode, theme } = themeFor(resolveTheme({ mode: "dark", palette: ["#123456"] }, false));
  expect(mode).toBe("dark");
  expect(theme).toMatchObject({ palette: ["#123456"], surface: "#18181b" });
  expect(theme).not.toHaveProperty("mode");
  expect(theme.font).toContain("sans-serif");
});
