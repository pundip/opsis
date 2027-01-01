import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Context, VisualData } from "./messages";
import { type Allowed, type Handlers, MOST_HEIGHT, MOST_MESSAGES, type Port, Session } from "./session";

const data: VisualData = {
  fields: [
    { name: "gifts.fund", label: "Fund", type: "string", role: "category" },
    { name: "gifts.total", label: "Total", type: "float", role: "value" },
  ],
  columns: [["Library", "Sport", null], [1, 2, 3]],
  rowCount: 3,
  truncated: false,
  highlight: null,
};
const context = { size: { width: 300, height: 200 }, mode: "light", selection: null } as unknown as Context;
const everything: Allowed = { select: ["gifts.fund"], drill: ["month", "year"], resize: true };

class FakePort implements Port {
  sent: { type: string; payload: Record<string, unknown> }[] = [];
  closed = false;
  onmessage: ((event: MessageEvent) => void) | null = null;
  postMessage = (message: unknown) => void this.sent.push(message as never);
  close = () => void (this.closed = true);
  say = (type: string, payload: unknown = null) => this.onmessage?.({ data: { opsis: 1, type, payload } } as MessageEvent);
  get last() {
    return this.sent.at(-1)!;
  }
}

function start(allowed: Allowed = everything) {
  const heard: [string, unknown][] = [];
  const handler = (name: string) => (value: unknown) => void heard.push([name, value]);
  const handlers = Object.fromEntries(
    ["onFail", "onDrawn", "onSelect", "onDrill", "onTooltip", "onHeight", "onLog", "onDrawing"].map((name) => [name, handler(name)]),
  ) as unknown as Handlers;
  const session = new Session(handlers);
  const port = new FakePort();
  const ready = () => session.hear({ opsis: 1, type: "ready", payload: null }, () => port);
  const of = (name: string) => heard.filter(([which]) => which === name).map(([, value]) => value);
  session.update({ data, config: { a: 1 }, context }, allowed);
  return { session, port, ready, of };
}

beforeEach(() => void vi.useFakeTimers());
afterEach(() => void vi.useRealTimers());

describe("Session", () => {
  it("sends everything once the frame is ready, and then only what changed", () => {
    const { session, port, ready, of } = start();
    expect(port.sent).toEqual([]);
    ready();
    expect(port.sent).toEqual([{ opsis: 1, type: "update", payload: { id: 1, data, config: { a: 1 }, context } }]);
    port.say("rendered", { id: 1 });
    expect(of("onDrawn")).toHaveLength(1);

    session.update({ data, config: { a: 1 }, context: { ...context } }, everything);
    expect(port.sent).toHaveLength(1);
    session.update({ data, config: { a: 1 }, context: { ...context, size: { width: 400, height: 200 } } }, everything);
    expect(port.last.payload).toEqual({ id: 2, context: { size: { width: 400, height: 200 } } });
    const filtered = { ...data, rowCount: 0 };
    session.update({ data: filtered, config: { a: 2 }, context }, everything);
    expect(port.last.payload).toEqual({ id: 3, data: filtered, config: { a: 2 }, context: { size: { width: 300, height: 200 } } });
  });

  it("gives up on a visual that does not load, start or draw in time", () => {
    const never = start();
    vi.advanceTimersByTime(29_999);
    expect(never.of("onFail")).toEqual([]);
    vi.advanceTimersByTime(1);
    expect(never.of("onFail")).toEqual([{ message: "The visual did not load." }]);

    const silent = start();
    silent.session.loaded();
    vi.advanceTimersByTime(5_000);
    expect(silent.of("onFail")).toEqual([{ message: "The visual did not start within 5 seconds." }]);

    const stuck = start();
    stuck.ready();
    stuck.session.loaded(); // the script was there before the page had finished
    vi.advanceTimersByTime(5_000);
    expect(stuck.of("onFail")).toEqual([{ message: "The visual took more than 5 seconds to draw." }]);
    expect(stuck.port.closed).toBe(true);
    stuck.port.say("rendered", { id: 1 });
    vi.advanceTimersByTime(60_000);
    expect(stuck.of("onFail")).toHaveLength(1);
    expect(stuck.of("onDrawn")).toEqual([]);
  });

  it("gives each drawing its own time, and the newest of several its full time", () => {
    const { session, port, ready, of } = start();
    ready();
    vi.advanceTimersByTime(4_000);
    session.update({ data, config: { a: 2 }, context }, everything);
    session.update({ data, config: { a: 3 }, context }, everything);
    port.say("rendered", { id: 1 });
    vi.advanceTimersByTime(4_000);
    expect(of("onFail")).toEqual([]);
    port.say("rendered", { id: 3 }); // it left the second one out
    vi.advanceTimersByTime(60_000);
    expect(of("onFail")).toEqual([]);
    session.update({ data, config: { a: 4 }, context }, everything);
    vi.advanceTimersByTime(4_000);
    // More changes do not give one that is stuck more time.
    session.update({ data, config: { a: 5 }, context }, everything);
    vi.advanceTimersByTime(1_000);
    expect(of("onFail")).toHaveLength(1);
  });

  it("says from when to when something is being drawn", () => {
    const { session, port, ready, of } = start();
    session.loaded();
    expect(of("onDrawing")).toEqual([]);
    ready();
    expect(of("onDrawing")).toEqual([true]);
    port.say("rendered", { id: 1 });
    expect(of("onDrawing")).toEqual([true, false]);
    session.update({ data, config: { a: 2 }, context }, everything);
    port.say("error", { message: "Out of ideas.", stack: "" });
    expect(of("onDrawing")).toEqual([true, false, true, false]);
    session.close();
    expect(of("onDrawing")).toHaveLength(4);
  });

  it("does not count the time it cannot be seen", () => {
    const { session, port, ready, of } = start();
    ready();
    session.setVisible(false);
    vi.advanceTimersByTime(600_000);
    session.setVisible(true);
    vi.advanceTimersByTime(4_999);
    expect(of("onFail")).toEqual([]);
    port.say("rendered", { id: 1 });
    session.setVisible(false);
    session.setVisible(true);
    vi.advanceTimersByTime(60_000);
    expect(of("onFail")).toEqual([]);
  });

  it("passes on a selection of values that the visual was given", () => {
    const { port, ready, of } = start();
    ready();
    port.say("select", { field: "gifts.fund", values: ["Sport"] });
    port.say("select", { field: "gifts.fund", values: ["Sport", "Made up"] });
    port.say("select", null);
    expect(of("onSelect")).toEqual([{ field: "gifts.fund", values: ["Sport"] }, { field: "gifts.fund", values: ["Sport"] }, null]);
    expect(of("onLog")).toEqual([{ level: "warn", message: "host.select: 1 value(s) left out, which are not in the data." }]);
    port.say("select", { field: "gifts.fund", values: ["Made up"] });
    port.say("select", { field: "gifts.total", values: [1] });
    port.say("select", { field: "users.email", values: ["Sport"] });
    expect(of("onSelect")).toHaveLength(3);
    expect(of("onLog").at(-1)).toEqual({ level: "warn", message: 'host.select was ignored: no value of "users.email" can be selected. Use gifts.fund.' });
  });

  it("does only what the manifest and the dashboard allow, and says why not", () => {
    const { port, ready, of } = start({ select: "it is off.", drill: "no date.", resize: false });
    ready();
    port.say("select", { field: "gifts.fund", values: ["Sport"] });
    port.say("select", null);
    port.say("drill", { grain: "month" });
    port.say("resize", { height: 900 });
    port.say("init");
    expect(of("onSelect").concat(of("onDrill"), of("onHeight"))).toEqual([]);
    expect(of("onLog").map((entry) => (entry as { message: string }).message)).toEqual([
      "host.select was ignored: it is off.",
      "host.select was ignored: it is off.",
      "host.drill was ignored: no date.",
      'host.requestResize was ignored: "resize" is not in the capabilities of the manifest.',
      "A message was ignored: it is not one that a visual can send, or it is too long.",
    ]);
    const other = start();
    other.ready();
    other.port.say("drill", { grain: "month" });
    other.port.say("drill", { grain: "decade" });
    expect(other.of("onDrill")).toEqual(["month"]);
  });

  it("limits the height a visual asks for, and how often it changes", () => {
    const { port, ready, of } = start();
    ready();
    for (const height of [10.2, 20, 30, 1e9]) port.say("resize", { height });
    expect(of("onHeight")).toEqual([11]);
    vi.advanceTimersByTime(250);
    expect(of("onHeight")).toEqual([11, MOST_HEIGHT]);
    vi.advanceTimersByTime(1_000);
    port.say("resize", { height: -5 });
    expect(of("onHeight")).toEqual([11, MOST_HEIGHT, 0]);
  });

  it("gives up on one that fails, or that sends messages without end", () => {
    const failed = start();
    failed.session.hear({ opsis: 1, type: "error", payload: { message: "Broken", stack: "at x" } }, () => failed.port);
    expect(failed.of("onFail")).toEqual([{ message: "Broken", detail: "at x" }]);
    failed.ready();
    expect(failed.port.sent).toEqual([]);

    const loud = start();
    loud.ready();
    for (let count = 0; count < MOST_MESSAGES + 5; count += 1) loud.port.say("tooltip", null);
    expect(loud.of("onFail")).toEqual([{ message: "The visual sent messages without end." }]);
    expect(loud.of("onTooltip").length).toBeLessThan(MOST_MESSAGES);
    expect(loud.port.onmessage).toBeNull();

    const spread = start();
    spread.ready();
    spread.port.say("rendered", { id: 1 });
    for (let second = 0; second < 5; second += 1) {
      for (let count = 0; count < MOST_MESSAGES / 2; count += 1) spread.port.say("tooltip", null);
      vi.advanceTimersByTime(1_000);
    }
    expect(spread.of("onFail")).toEqual([]);
  });

  it("says goodbye, and then nothing more", () => {
    const { session, port, ready, of } = start();
    ready();
    session.close();
    expect(port.last.type).toBe("destroy");
    expect(port.closed).toBe(true);
    session.update({ data, config: { a: 9 }, context }, everything);
    vi.advanceTimersByTime(60_000);
    expect(port.last.type).toBe("destroy");
    expect(of("onFail")).toEqual([]);
  });
});
