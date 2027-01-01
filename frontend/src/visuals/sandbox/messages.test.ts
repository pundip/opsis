import { describe, expect, it } from "vitest";
import { MOST_SELECTED, readFrameMessage } from "./messages";

const read = (type: string, payload?: unknown) => readFrameMessage({ opsis: 1, type, payload });

describe("readFrameMessage", () => {
  it("reads each message a visual can send", () => {
    expect(read("ready", null)).toEqual({ type: "ready" });
    expect(read("rendered", { id: 3 })).toEqual({ type: "rendered", id: 3 });
    expect(read("select", null)).toEqual({ type: "select", selection: null });
    expect(read("select", { field: "a.b", values: ["x", 1, true] })).toEqual({ type: "select", selection: { field: "a.b", values: ["x", 1, true] } });
    expect(read("drill", { grain: "month" })).toEqual({ type: "drill", grain: "month" });
    expect(read("tooltip", null)).toEqual({ type: "tooltip", tip: null });
    expect(read("tooltip", { x: 1, y: 2.5, items: [{ label: "A", value: "1" }] })).toEqual({ type: "tooltip", tip: { x: 1, y: 2.5, items: [{ label: "A", value: "1" }] } });
    expect(read("resize", { height: 300 })).toEqual({ type: "resize", height: 300 });
    expect(read("log", { level: "warn", message: "hm" })).toEqual({ type: "log", entry: { level: "warn", message: "hm" } });
    expect(read("error", { message: "no", stack: "at x" })).toEqual({ type: "error", message: "no", stack: "at x" });
  });

  it("drops what is not one of them", () => {
    for (const data of [null, undefined, 1, "ready", [], {}, { type: "ready" }, { opsis: 2, type: "ready" }, { opsis: 1 }, { opsis: 1, type: "init" }, { opsis: 1, type: 7 }]) {
      expect(readFrameMessage(data)).toBeNull();
    }
    for (const [type, ...payloads] of [
      ["rendered", null, {}, { id: "3" }, { id: NaN }],
      ["select", undefined, "a.b", { field: 1, values: [] }, { field: "a.b" }, { field: "a.b", values: "x" }, { field: "a.b", values: [{ a: 1 }] }, { field: "a.b", values: [["x"]] }, { field: "a.b", values: [Infinity] }, { field: "a".repeat(300), values: ["x"] }, { field: "a.b", values: ["x".repeat(3000)] }, { field: "a.b", values: Array(MOST_SELECTED + 1).fill("x") }],
      ["drill", null, {}, { grain: 1 }],
      ["tooltip", undefined, {}, { x: "1", y: 1, items: [] }, { x: 1, y: 1 }, { x: Infinity, y: 1, items: [] }],
      ["resize", null, {}, { height: "300" }, { height: NaN }],
      ["log", null, { level: "debug", message: "x" }, { message: "x" }],
      ["error", null],
    ] as [string, ...unknown[]][]) {
      for (const payload of payloads) expect(read(type, payload), `${type} ${JSON.stringify(payload)}`).toBeNull();
    }
  });

  it("keeps nothing but what it knows, cut to size", () => {
    const more = { opsis: 1, type: "tooltip", extra: 1, payload: { x: 0, y: 0, html: "<b>", items: [{ label: "L".repeat(500), value: 5, onclick: "x" }, null, "text"] } };
    expect(readFrameMessage(more)).toEqual({ type: "tooltip", tip: { x: 0, y: 0, items: [{ label: "L".repeat(200), value: "" }] } });
    const many = read("tooltip", { x: 0, y: 0, items: Array(50).fill({ label: "a", value: "b" }) });
    expect(many).toMatchObject({ tip: { items: { length: 20 } } });
    expect(read("log", { level: "info", message: "x".repeat(5000) })).toEqual({ type: "log", entry: { level: "info", message: "x".repeat(2000) } });
    expect(read("log", { level: "info", message: { toString: () => "x" } })).toMatchObject({ entry: { message: "" } });
    expect(read("error", {})).toEqual({ type: "error", message: "It stopped with an error.", stack: "" });
  });

  it("leaves empty and repeated values out of a selection", () => {
    expect(read("select", { field: "a.b", values: ["x", null, "x", "y"] })).toMatchObject({ selection: { values: ["x", "y"] } });
    expect(read("select", { field: "a.b", values: [null] })).toMatchObject({ selection: { values: [] } });
  });
});
