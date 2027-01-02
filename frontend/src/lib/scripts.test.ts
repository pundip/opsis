import { describe, expect, it } from "vitest";
import { type Script, type ScriptTest, TEMPLATES, datasetNameFor, explain, knownTables, packagesIn } from "./scripts";

describe("scripts", () => {
  it("reads packages from lines and commas, without comments", () => {
    expect(packagesIn("paramiko==4.0.0\n\n  boto3==1.40.1, zeep==4.3.1 # soap\n# nothing\n")).toEqual([
      "paramiko==4.0.0", "boto3==1.40.1", "zeep==4.3.1",
    ]);
  });

  it("names a dataset after its table", () => {
    expect(datasetNameFor("Orders", [])).toBe("orders");
    expect(datasetNameFor("Kunden & Co.", [])).toBe("kunden_co");
    expect(datasetNameFor("2026 sales", [])).toBe("t_2026_sales");
    expect(datasetNameFor("日本", [])).toBe("t");
    expect(datasetNameFor("orders", ["orders", "orders_2"])).toBe("orders_3");
    expect(datasetNameFor("x".repeat(90), [])).toMatch(/^[a-z][a-z0-9_]{0,62}$/);
  });

  it("says where a script failed, and what ended it", () => {
    expect(explain({ kind: "script", type: "KeyError", message: "'id'", line: 12 })).toBe("Line 12: KeyError. 'id'");
    expect(explain({ kind: "script", type: "ValueError", message: "", line: null })).toBe("ValueError");
    expect(explain({ kind: "time", message: "It took longer than 5 minutes." })).toBe("It took longer than 5 minutes.");
  });

  it("knows the tables of the last run, the test and the datasets", () => {
    const dataset = { id: "1", name: "orders", label: "Orders", table: "orders" } as Script["datasets"][number];
    const script = {
      tables: [{ name: "orders", rows: 3, columns: ["id"] }],
      datasets: [dataset, { ...dataset, id: "2", table: "gone" }],
    } as Script;
    const test = { tables: [{ name: "orders", columns: [{ name: "id" }, { name: "sum" }] }, { name: "more", columns: [] }] } as unknown as ScriptTest;
    expect(knownTables(script, test).map((t) => [t.name, t.columns, t.datasets.length])).toEqual([
      ["orders", ["id", "sum"], 1], ["more", [], 0], ["gone", [], 1],
    ]);
    expect(knownTables(null, undefined)).toEqual([]);
  });

  it("starts from examples that use opsis", () => {
    for (const template of TEMPLATES) expect(template.code).toMatch(/^import opsis\n/);
    expect(new Set(TEMPLATES.map((t) => t.id)).size).toBe(TEMPLATES.length);
  });
});
