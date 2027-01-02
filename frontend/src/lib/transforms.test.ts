import { describe, expect, it } from "vitest";
import type { Job } from "./data";
import { placeLineage, linkOf } from "./lineageGraph";
import {
  type SchemaTable, type TransformDefinition, applyLocal, asSteps, chainsOf, failureOf, insertAfter,
  moveStep, newStepId, parseFilter, sqlAliases, sseEvent, stepOfPath, stepsOf, suggestionsAt, withSteps,
} from "./transforms";

describe("parseFilter", () => {
  it("reads text as contained, exact or starting with", () => {
    expect(parseFilter("vic", "region", "string")).toEqual({ column: "region", op: "contains", value: "vic" });
    expect(parseFilter("=VIC", "region", "string")).toEqual({ column: "region", op: "eq", value: "VIC" });
    expect(parseFilter("!=VIC", "region", "string")).toEqual({ column: "region", op: "ne", value: "VIC" });
    expect(parseFilter("^V", "region", "string")).toEqual({ column: "region", op: "starts", value: "V" });
    expect(parseFilter("  ", "region", "string")).toBeNull();
  });

  it("reads comparisons of numbers and dates", () => {
    expect(parseFilter(">= 100", "amount", "decimal")).toEqual({ column: "amount", op: "gte", value: 100 });
    expect(parseFilter("<5", "amount", "integer")).toEqual({ column: "amount", op: "lt", value: 5 });
    expect(parseFilter("42", "amount", "integer")).toEqual({ column: "amount", op: "eq", value: 42 });
    expect(parseFilter(">2026-01-01", "given", "date")).toEqual({ column: "given", op: "gt", value: "2026-01-01" });
    expect(parseFilter(">ten", "amount", "integer")).toEqual({ error: "Type a number, for example >100." });
    expect(parseFilter(">", "amount", "integer")).toEqual({ error: "Type a value after the comparison." });
  });

  it("reads empty, not empty and booleans", () => {
    expect(parseFilter("empty", "note", "string")).toEqual({ column: "note", op: "null" });
    expect(parseFilter("not empty", "amount", "decimal")).toEqual({ column: "amount", op: "notnull" });
    expect(parseFilter("yes", "active", "boolean")).toEqual({ column: "active", op: "eq", value: true });
    expect(parseFilter("!=true", "active", "boolean")).toEqual({ column: "active", op: "ne", value: true });
    expect(parseFilter("maybe", "active", "boolean")).toEqual({ error: "Type true or false." });
  });
});

describe("applyLocal", () => {
  const columns = [
    { name: "region", type: "string" },
    { name: "amount", type: "decimal" },
  ];
  const rows = [["VIC", "30.00"], ["NSW", "100.00"], ["QLD", null], ["VIC", "5.50"]];

  it("filters and sorts as the server does, empty values last", () => {
    expect(applyLocal(rows, columns, null, [{ column: "region", op: "contains", value: "vi" }])).toEqual([
      ["VIC", "30.00"],
      ["VIC", "5.50"],
    ]);
    expect(applyLocal(rows, columns, { column: "amount", desc: false }, []).map((r) => r[1])).toEqual(["5.50", "30.00", "100.00", null]);
    expect(applyLocal(rows, columns, { column: "amount", desc: true }, []).map((r) => r[1])).toEqual(["100.00", "30.00", "5.50", null]);
    expect(applyLocal(rows, columns, null, [{ column: "amount", op: "gt", value: 10 }])).toHaveLength(2);
    expect(applyLocal(rows, columns, null, [{ column: "amount", op: "null" }])).toEqual([["QLD", null]]);
  });
});

describe("steps", () => {
  const steps = [
    { id: "source", name: "Source", sql: "SELECT * FROM gifts" },
    { id: "trim", name: "Trim code", sql: "SELECT * FROM prev" },
    { id: "join", name: "Join", sql: "SELECT * FROM prev" },
  ];

  it("makes step ids that are free and valid, as the server does", () => {
    expect(newStepId(["source"], "trim")).toBe("trim");
    expect(newStepId(["trim", "trim_2"], "trim")).toBe("trim_3");
    expect(newStepId([], "2 Fix!")).toBe("s_2_fix");
    expect(newStepId([], "")).toBe("step");
  });

  it("moves, inserts and finds steps", () => {
    expect(moveStep(steps, 2, -1).map((s) => s.id)).toEqual(["source", "join", "trim"]);
    expect(moveStep(steps, 0, -1)).toBe(steps);
    const added = { id: "calc", name: "GST", sql: "SELECT *, amount * 1.1 AS gst FROM prev" };
    expect(insertAfter(steps, "source", added).map((s) => s.id)).toEqual(["source", "calc", "trim", "join"]);
    expect(insertAfter(steps, null, added).map((s) => s.id)).toEqual(["source", "trim", "join", "calc"]);
    expect(stepOfPath("/steps/2/sql")).toBe(2);
    expect(stepOfPath("/name")).toBeNull();
  });

  it("shows one query as one step and turns it into steps", () => {
    const one: TransformDefinition = { name: "t", mode: "query", query: "SELECT 1 AS x FROM gifts" };
    expect(stepsOf(one)).toEqual([{ id: "query", name: "Query", sql: "SELECT 1 AS x FROM gifts" }]);
    expect(withSteps(one, [{ id: "query", name: "Query", sql: "SELECT 2 AS x FROM gifts" }]).query).toBe("SELECT 2 AS x FROM gifts");
    expect(asSteps(one)).toEqual({ name: "t", mode: "steps", steps: [{ id: "source", name: "Query", sql: "SELECT 1 AS x FROM gifts" }] });
  });
});

describe("SQL suggestions", () => {
  const schema: SchemaTable[] = [
    { name: "gifts", label: "Gifts", kind: "source", hasData: true, columns: [{ name: "amount", type: "decimal" }, { name: "code", type: "string" }] },
    { name: "a_codes", label: "Codes", kind: "transform", hasData: true, columns: [{ name: "label", type: "string" }] },
  ];

  it("knows the names given to tables", () => {
    const aliases = sqlAliases("SELECT * FROM gifts g JOIN a_codes AS c ON c.code = g.code WHERE x", ["gifts", "a_codes"]);
    expect(Object.fromEntries(aliases)).toEqual({ gifts: "gifts", g: "gifts", a_codes: "a_codes", c: "a_codes" });
    expect(Object.fromEntries(sqlAliases("SELECT * FROM gifts WHERE amount > 1", ["gifts"]))).toEqual({ gifts: "gifts" });
  });

  it("offers a table's columns after its alias and a dot", () => {
    const sql = "SELECT g. FROM gifts AS g";
    const found = suggestionsAt("SELECT g.", sql, schema);
    expect(found.map((s) => s.label)).toEqual(["amount", "code"]);
    expect(found[0]).toMatchObject({ kind: "column", detail: "gifts.amount decimal" });
  });

  it("offers the raw data that is kept, whole or after raw and a dot", () => {
    const kept = schema.map((table) => ({ ...table, raw: table.name === "gifts" }));
    expect(suggestionsAt("SELECT * FROM raw.g", "SELECT * FROM raw.g", kept).map((s) => s.insert)).toEqual(["gifts"]);
    expect(suggestionsAt("SELECT * FROM ", "SELECT * FROM ", kept).map((s) => s.insert)).toContain("raw.gifts");
    expect(suggestionsAt("SELECT * FROM ", "SELECT * FROM ", schema).map((s) => s.insert)).not.toContain("raw.gifts");
    const old = schema.map((table) => ({ ...table, history: table.name === "gifts" }));
    expect(suggestionsAt("SELECT * FROM history.", "SELECT * FROM history.", old).map((s) => s.insert)).toEqual(["gifts"]);
    expect(suggestionsAt("SELECT * FROM ", "SELECT * FROM ", old).map((s) => s.insert)).toContain("history.gifts");
    expect([...sqlAliases("SELECT * FROM history.gifts h", ["gifts"]).entries()]).toContainEqual(["h", "gifts"]);
    // A query of raw data knows its columns, by its name and by another one.
    for (const [before, sql] of [["SELECT gifts.", "SELECT gifts. FROM raw.gifts"], ["SELECT r.", "SELECT r. FROM raw.gifts AS r"]] as const) {
      expect(suggestionsAt(before, sql, kept).map((s) => s.label)).toEqual(["amount", "code"]);
    }
    // Somebody who calls a table raw gets its columns.
    expect(suggestionsAt("SELECT raw.", "SELECT raw. FROM a_codes AS raw", kept).map((s) => s.label)).toEqual(["label"]);
  });

  it("offers the columns of what the SQL reads, prev's, the tables and keywords", () => {
    const found = suggestionsAt("SELECT ", "SELECT  FROM prev JOIN a_codes ON true", schema, [{ name: "region", type: "string" }]);
    const labels = found.map((s) => s.label);
    expect(labels.slice(0, 2)).toEqual(["region", "label"]);
    expect(labels).toContain("gifts");
    expect(labels).toContain("prev");
    expect(labels).toContain("SELECT");
  });
});

describe("jobs and builds", () => {
  const job = (id: string, chainId: string | null, status: Job["status"] = "succeeded", result: Job["result"] = null): Job => ({
    id, type: "transform.build", status, datasetId: id, full: false, attempts: 1, error: null, result, chainId,
    createdAt: "2026-11-29T00:00:00Z", startedAt: null, finishedAt: null,
  });

  it("groups the builds of one chain where its newest was listed", () => {
    const groups = chainsOf([job("c", "x"), job("r", null), job("b", "x"), job("a", "y")]);
    expect(groups.map((g) => [g.chainId, g.jobs.map((j) => j.id)])).toEqual([
      ["x", ["c", "b"]],
      [null, ["r"]],
      ["y", ["a"]],
    ]);
  });

  it("finds a failed build's step", () => {
    const failure = { kind: "binder", title: "A name is wrong", message: "no column x", line: 2, column: 3, dataFree: true, stepId: "s2", stepName: "Step 2" };
    expect(failureOf(job("a", null, "failed", { failure }))?.stepId).toBe("s2");
    expect(failureOf(job("a", null, "succeeded", { failure }))).toBeNull();
  });
});

describe("the agent's events", () => {
  it("reads one server-sent event and skips keep-alive comments", () => {
    expect(sseEvent(": keep-alive\nevent: step\ndata: {\"ok\":true}")).toEqual({ event: "step", data: { ok: true } });
    expect(sseEvent(": keep-alive")).toBeNull();
  });
});

describe("lineage", () => {
  const lineage = {
    nodes: [
      { id: "connection:1", kind: "connection" as const, name: "pg", label: "pg" },
      { id: "dataset:gifts", kind: "source" as const, name: "gifts", label: "Gifts", datasetId: "g1", hasData: true },
      { id: "dataset:clean", kind: "transform" as const, name: "clean", label: "Clean", datasetId: "t1", hasData: true },
      { id: "table:clean", kind: "table" as const, name: "clean", label: "clean" },
      { id: "dashboard:d1", kind: "dashboard" as const, name: "Gifts", label: "Gifts", dashboardId: "d1" },
    ],
    edges: [
      { from: "connection:1", to: "dataset:gifts" },
      { from: "dataset:gifts", to: "dataset:clean" },
      { from: "dataset:clean", to: "table:clean" },
      { from: "table:clean", to: "dashboard:d1" },
    ],
  };

  it("places what reads to the right of what it reads", () => {
    const placed = placeLineage(lineage);
    const x = Object.fromEntries(placed.nodes.map((n) => [n.id, n.x]));
    expect(x["connection:1"]!).toBeLessThan(x["dataset:gifts"]!);
    expect(x["dataset:gifts"]!).toBeLessThan(x["dataset:clean"]!);
    expect(x["table:clean"]!).toBeLessThan(x["dashboard:d1"]!);
  });

  it("leaves out hidden kinds and their edges", () => {
    const placed = placeLineage(lineage, new Set(["connection", "table"]));
    expect(placed.nodes.map((n) => n.id)).toEqual(["dataset:gifts", "dataset:clean", "dashboard:d1"]);
    expect(placed.edges).toEqual([{ from: "dataset:gifts", to: "dataset:clean" }]);
  });

  it("links each node to its page", () => {
    expect(lineage.nodes.map(linkOf)).toEqual(["/connections", "/datasets/g1", "/transforms/t1", "/model", "/dashboards/d1"]);
  });
});
