import { describe, expect, it } from "vitest";
import { EMPTY_STATE, type Item, type SlicerOptions, type Spec, type ViewState } from "./dashboard";
import {
  EVERYTHING,
  NOTHING,
  RELATIVE_CHOICES,
  type Path,
  type Ticked,
  type Value,
  dayScale,
  isDay,
  lastN,
  missingFrom,
  numberScale,
  pick,
  readBetween,
  readDates,
  readTicked,
  relativeLabel,
  selectedIn,
  selectionLabel,
  slicerName,
  slicersElsewhere,
  splitAt,
  tickOf,
  toggle,
  valueLabel,
  withSelection,
  writeTicked,
} from "./slicers";

const calendar = { timezone: "Australia/Melbourne", weekStart: "monday" as const, fiscalYearStartMonth: 7, fiscalYearLabel: "fy_end_year" as const };
const slicer = (id: string, options: Partial<SlicerOptions> = {}, field: NonNullable<Item["bindings"]>["field"] = ["donors.region"], extra: Partial<Item> = {}): Item => ({
  id, visual: "slicer", position: { x: 0, y: 0, w: 3, h: 4 }, bindings: { field }, slicer: { type: "list", ...options }, ...extra,
});
const kpi = (id: string, page?: string): Item => ({ id, visual: "kpi", position: { x: 0, y: 0, w: 3, h: 3 }, ...(page ? { page } : {}) });
const dashboard = (items: Item[], extra: Partial<Spec> = {}): Spec => ({
  specVersion: 2, title: "T", layout: { columns: 12, rowHeight: 40 }, items, ...extra,
});
const PLACES = ["regions.state", "regions.city"];
const place = slicer("place", { type: "hierarchy" }, PLACES);

describe("the selection in the view state", () => {
  const spec = dashboard([
    slicer("plain"),
    slicer("starts", { default: ["VIC"] }),
    slicer("a", { syncGroup: "shared" }),
    slicer("b", { syncGroup: "shared", default: ["NSW"] }),
  ]);
  const [plain, starts, a, b] = spec.items as [Item, Item, Item, Item];

  it("is what the viewer chose, or else the default of the slicer or its group", () => {
    expect(spec.items.map((item) => selectedIn(spec, EMPTY_STATE, item))).toEqual([undefined, ["VIC"], ["NSW"], ["NSW"]]);
    const state: ViewState = { ...EMPTY_STATE, slicers: { plain: ["QLD"], starts: null, shared: ["ACT"] } };
    expect(spec.items.map((item) => selectedIn(spec, state, item))).toEqual([["QLD"], null, ["ACT"], ["ACT"]]);
  });

  it("is kept for the whole group, and cleared with null only where there is a default", () => {
    expect(withSelection(spec, EMPTY_STATE, a, ["ACT"]).slicers).toEqual({ shared: ["ACT"] });
    const state: ViewState = { ...EMPTY_STATE, slicers: { plain: ["QLD"], starts: ["QLD"], shared: ["ACT"] }, page: "two" };
    expect(withSelection(spec, state, plain, null)).toEqual({ ...state, slicers: { starts: ["QLD"], shared: ["ACT"] } });
    expect(withSelection(spec, state, starts, null).slicers.starts).toBeNull();
    expect(withSelection(spec, state, b, null).slicers.shared).toBeNull();
    expect(state.slicers.plain).toEqual(["QLD"]); // the state given is left as it was
  });
});

describe("ticked values", () => {
  const list = slicer("region");

  it("read and write as the server takes them", () => {
    for (const [selected, ticked] of [
      [["VIC", null], { paths: [["VIC"], [null]], except: false }],
      [{ except: ["VIC", 5] }, { paths: [["VIC"], [5]], except: true }],
      ["all", EVERYTHING],
      [null, NOTHING],
    ] as [unknown, Ticked][]) {
      expect(readTicked(list, selected)).toEqual(ticked);
      expect(writeTicked(list, ticked)).toEqual(selected);
    }
    const places = [["VIC", "Melbourne"], ["NSW"]];
    expect(writeTicked(place, readTicked(place, places))).toEqual(places);
    expect(writeTicked(place, readTicked(place, { except: places }))).toEqual({ except: places });
  });

  it("leave out what does not fit, as the server does", () => {
    for (const selected of [undefined, "VIC", 5, { min: 1 }, { except: "VIC" }, {}]) expect(readTicked(list, selected)).toEqual(NOTHING);
    expect(readTicked(list, [["VIC"], "NSW", { a: 1 }]).paths).toEqual([["NSW"]]);
    expect(readTicked(place, ["VIC", [], ["VIC"], ["a", "b", "c"], [["a"]]]).paths).toEqual([["VIC"]]);
  });

  it("show a value below a ticked one as ticked, and one above as ticked in part", () => {
    const some: Ticked = { except: false, paths: [["VIC"], ["NSW", "Sydney"]] };
    const all: Ticked = { ...some, except: true };
    const places: Path[] = [["VIC"], ["VIC", "Melbourne"], ["NSW"], ["NSW", "Sydney"], ["NSW", "Newcastle"], ["QLD"]];
    expect(places.map((path) => tickOf(some, path))).toEqual(["on", "on", "part", "on", "off", "off"]);
    expect(places.map((path) => tickOf(all, path))).toEqual(["off", "off", "part", "off", "on", "on"]);
  });
});

describe("toggle", () => {
  const values: Record<string, Value[]> = {
    "[]": ["VIC", "NSW", "QLD"],
    '["VIC"]': ["Melbourne", "Geelong", null],
    '["NSW"]': ["Sydney", "Newcastle"],
    '["QLD"]': ["Brisbane"],
  };
  const known = (above: Path) => values[JSON.stringify(above)] ?? null;
  const ticks = (paths: Path[], except = false): Ticked => ({ paths, except });

  it("ticks and unticks values", () => {
    expect(toggle(NOTHING, ["VIC"], known)).toEqual(ticks([["VIC"]]));
    expect(toggle(ticks([["VIC"], ["NSW"]]), ["VIC"], known)).toEqual(ticks([["NSW"]]));
    expect(toggle(EVERYTHING, ["VIC"], known)).toEqual(ticks([["VIC"]], true));
    expect(toggle(ticks([["VIC"], ["NSW"]], true), ["VIC"], known)).toEqual(ticks([["NSW"]], true));
    expect(toggle(ticks([["VIC"]], true), ["VIC"], known)).toEqual(EVERYTHING);
  });

  it("ticks a value whole when it was ticked in part", () => {
    expect(toggle(ticks([["VIC", "Geelong"], ["NSW"]]), ["VIC"], known)).toEqual(ticks([["NSW"], ["VIC"]]));
    expect(toggle(ticks([["VIC", "Geelong"], ["NSW"]], true), ["VIC"], known)).toEqual(ticks([["NSW"], ["VIC"]], true));
  });

  it("lists the others when one below a ticked value is unticked", () => {
    expect(splitAt(ticks([["VIC"]]), ["VIC", "Geelong"])).toEqual([["VIC"]]);
    expect(splitAt(ticks([["a"]]), ["a", "b", "c"])).toEqual([["a"], ["a", "b"]]);
    expect(splitAt(ticks([["VIC"]]), ["VIC"])).toEqual([]);
    expect(splitAt(ticks([["NSW"]]), ["VIC", "Geelong"])).toEqual([]);
    const rest = ticks([["NSW"], ["VIC", "Melbourne"], ["VIC", null]]);
    expect(toggle(ticks([["VIC"], ["NSW"]]), ["VIC", "Geelong"], known)).toEqual(rest);
    // The same after Select all: one of the values taken out whole is ticked again.
    expect(toggle(ticks([["VIC"], ["NSW"]], true), ["VIC", "Geelong"], known)).toEqual({ ...rest, except: true });
    // Two levels down, the others at both are listed.
    const deep = (above: Path) => ({ '["a"]': ["b", "x"], '["a","b"]': ["c", "y"] })[JSON.stringify(above)] ?? null;
    expect(toggle(ticks([["a"]]), ["a", "b", "c"], deep)).toEqual(ticks([["a", "x"], ["a", "b", "y"]]));
  });

  it("cannot when the others are not all known", () => {
    expect(toggle(ticks([["VIC"]]), ["VIC", "Geelong"], () => null)).toBeNull();
    expect(toggle(ticks([["VIC"]]), ["VIC"], () => null)).toEqual(NOTHING);
  });

  it("selects nothing once every value is unticked", () => {
    expect(toggle(ticks([["VIC"], ["QLD"]], true), ["NSW"], known)).toBe(NOTHING);
    expect(toggle(ticks([["VIC"], ["QLD"]], true), ["NSW", "Sydney"], known)).toEqual(ticks([["VIC"], ["QLD"], ["NSW", "Sydney"]], true));
    // Not when there are more values than were listed.
    expect(toggle(ticks([["VIC"], ["QLD"]], true), ["NSW"], () => null)).toEqual(ticks([["VIC"], ["QLD"], ["NSW"]], true));
  });
});

describe("a slicer that selects one value", () => {
  it("replaces the value, or clears it", () => {
    expect(pick(NOTHING, ["VIC"])).toEqual({ paths: [["VIC"]], except: false });
    expect(pick({ paths: [["VIC"]], except: false }, ["NSW"])).toEqual({ paths: [["NSW"]], except: false });
    expect(pick({ paths: [["VIC"]], except: false }, ["VIC"])).toEqual(NOTHING);
    // A value below the one selected is another choice, not the same one.
    expect(pick({ paths: [["VIC"]], except: false }, ["VIC", "Geelong"])).toEqual({ paths: [["VIC", "Geelong"]], except: false });
    expect(pick({ paths: [["VIC"], ["NSW"]], except: false }, ["VIC"])).toEqual({ paths: [["VIC"]], except: false });
    expect(pick(EVERYTHING, ["VIC"])).toEqual({ paths: [["VIC"]], except: false });
  });
});

describe("selected values that are not offered", () => {
  it("are listed at their own level", () => {
    const ticked: Ticked = { except: false, paths: [["VIC"], ["NSW", "Sydney"], ["NSW", "Newcastle"], ["WA", "Perth"]] };
    expect(missingFrom(ticked, [], ["VIC", "QLD"])).toEqual(["NSW", "WA"]);
    expect(missingFrom(ticked, ["NSW"], ["Sydney"])).toEqual(["Newcastle"]);
    expect(missingFrom(ticked, ["VIC"], [])).toEqual([]);
    expect(missingFrom({ ...ticked, except: true }, [], [])).toEqual([]);
  });
});

describe("numbers", () => {
  it("reads what is a number and ignores the rest", () => {
    expect(readBetween({ min: 0, max: 5 })).toEqual({ min: 0, max: 5 });
    expect(readBetween({ min: 5, max: 5 })).toEqual({ min: 5, max: 5 });
    expect(readBetween({ min: 6, max: 5 })).toEqual({});
    expect(readBetween({ min: "5", max: NaN })).toEqual({});
    for (const other of [undefined, null, [1, 2], "all"]) expect(readBetween(other)).toEqual({});
  });

  it("slides over round numbers between the lowest and the highest", () => {
    const scale = numberScale(3, 1003)!;
    expect([0, 1, 2, scale.stops].map(scale.valueAt)).toEqual([3, 10, 20, 1003]);
    expect([3, 10, 14, 16, 1003, -5, 5000].map(scale.stopOf)).toEqual([0, 1, 1, 2, scale.stops, 0, scale.stops]);
    for (const [low, high] of [[0, 1], [0.25, 0.75], [-120.5, 88], [1, 2_500_000], [0.0001, 0.0009]] as [number, number][]) {
      const made = numberScale(low, high)!;
      const values = Array.from({ length: made.stops + 1 }, (_, stop) => made.valueAt(stop));
      expect([values[0], values.at(-1)]).toEqual([low, high]);
      expect(values).toEqual([...values].sort((a, b) => a - b));
      expect(new Set(values).size).toBe(values.length);
      expect(values.map(made.stopOf)).toEqual(values.map((_, stop) => stop));
      expect(made.stops).toBeGreaterThan(20);
      expect(made.stops).toBeLessThan(210);
    }
    expect(numberScale(1, 5)!.stops).toBe(4); // whole numbers stay whole
    for (const [low, high] of [[5, 5], [null, 5], [1, undefined], ["1", "5"]]) expect(numberScale(low, high)).toBeNull();
  });
});

describe("dates", () => {
  const date = (dateMode?: SlicerOptions["dateMode"]) => slicer("day", { type: "date", dateMode }, ["gifts.day"]);

  it("uses only what its mode shows", () => {
    const range = { from: "2026-01-01", to: "2026-03-31", relative: "last_7_days" };
    expect(readDates(date(), range)).toEqual({ from: "2026-01-01", to: "2026-03-31" });
    expect(readDates(date("before"), range)).toEqual({ to: "2026-03-31" });
    expect(readDates(date("after"), range)).toEqual({ from: "2026-01-01" });
    expect(readDates(date("relative"), range)).toEqual({ relative: "last_7_days" });
    expect(readDates(date("relative"), { relative: "all_time" })).toEqual({});
    expect(readDates(date("relative"), { relative: "next_week" })).toEqual({});
    expect(readDates(date(), { from: "2026-04-01", to: "2026-03-31" })).toEqual({});
    expect(readDates(date(), { from: "2026-02-30", to: "2026-03-31" })).toEqual({ to: "2026-03-31" });
    for (const other of [null, undefined, [], "all"]) expect(readDates(date(), other)).toEqual({});
  });

  it("knows a day of the calendar", () => {
    for (const day of ["2026-02-28", "2024-02-29", "0001-01-01", "9999-12-31"]) expect(isDay(day)).toBe(true);
    for (const other of ["2026-02-29", "2026-2-1", "20260201", "0000-01-01", "2026-02-01T00:00:00", "", null, 5]) expect(isDay(other)).toBe(false);
  });

  it("slides by the day", () => {
    const scale = dayScale("2025-12-30", "2026-01-02")!;
    expect([0, 1, 2, 3].map(scale.valueAt)).toEqual(["2025-12-30", "2025-12-31", "2026-01-01", "2026-01-02"]);
    expect(["2025-12-30", "2026-01-01", "2020-01-01", "2030-01-01"].map(scale.stopOf)).toEqual([0, 2, 0, 3]);
    expect(dayScale("2026-01-01", "2026-01-01")).toBeNull();
    expect(dayScale(null, "2026-01-01")).toBeNull();
  });

  it("names every relative range the server knows", () => {
    expect(lastN("last_7_days")).toEqual({ count: 7, unit: "day" });
    expect(lastN("last_2_fiscal_years")).toEqual({ count: 2, unit: "fiscal_year" });
    for (const other of ["last_week", "this_month", "last_0_days", "last_12345_days", undefined]) expect(lastN(other)).toBeUndefined();
    const labels: Record<string, string> = {
      this_fiscal_year: "This financial year",
      last_week: "Last week",
      this_quarter: "This calendar quarter",
      year_to_date: "Calendar year to date",
      last_90_days: "Last 90 days",
      last_3_fiscal_years: "Last 3 financial years",
      last_1_days: "Today",
      last_1_months: "Month to date",
      all_time: "All dates",
      unheard_of: "unheard_of",
    };
    expect(Object.fromEntries(Object.keys(labels).map((name) => [name, relativeLabel(name)]))).toEqual(labels);
    for (const name of RELATIVE_CHOICES) expect(readDates(date("relative"), { relative: name })).toEqual({ relative: name });
    expect(new Set(RELATIVE_CHOICES.map(relativeLabel)).size).toBe(RELATIVE_CHOICES.length);
  });
});

describe("a selection in words", () => {
  const label = (item: Item, selected: unknown) => selectionLabel(item, selected, calendar);

  it("names one or two values and counts more", () => {
    const list = slicer("region");
    expect(label(list, undefined)).toBeNull();
    expect(label(list, null)).toBeNull();
    expect(label(list, "all")).toBe("All");
    expect(label(list, ["VIC"])).toBe("VIC");
    expect(label(list, ["VIC", null])).toBe("VIC, (blank)");
    expect(label(list, ["VIC", "NSW", "QLD"])).toBe("3 selected");
    expect(label(list, { except: ["VIC"] })).toBe("All but VIC");
    expect(label(list, { except: ["VIC", "NSW"] })).toBe("All but VIC and NSW");
    expect(label(list, { except: ["VIC", "NSW", "QLD"] })).toBe("All but 3");
    const years = slicer("fy", {}, [{ field: "gifts.day", grain: "fiscal_year" }]);
    expect(label(years, ["2025-07-01"])).toBe("FY2026");
    const when = slicer("when", { type: "hierarchy" }, [{ field: "gifts.day", grain: "fiscal_year" }, { field: "gifts.day", grain: "month" }]);
    expect(label(when, [["2025-07-01"], ["2024-07-01", "2024-08-01"]])).toBe("FY2026, Aug 2024");
  });

  it("names ranges", () => {
    const amount = slicer("amount", { type: "between" }, ["gifts.amount"]);
    expect(label(amount, { min: 0, max: 1500.5 })).toBe("0 to 1,500.5");
    expect(label(amount, { min: 1000 })).toBe("1,000 or more");
    expect(label(amount, { max: 10 })).toBe("10 or less");
    expect(label(amount, {})).toBeNull();
    const day = slicer("day", { type: "date" }, ["gifts.day"]);
    expect(label(day, { from: "2025-07-01", to: "2026-06-30" })).toBe("1 Jul 2025 to 30 Jun 2026");
    expect(label(day, { from: "2025-07-01", to: "2025-07-01" })).toBe("1 Jul 2025");
    expect(label(day, { from: "2025-07-01" })).toBe("From 1 Jul 2025");
    expect(label(day, { to: "2025-07-01" })).toBe("Up to 1 Jul 2025");
    expect(label(slicer("r", { type: "date", dateMode: "relative" }, ["gifts.day"]), { relative: "last_30_days" })).toBe("Last 30 days");
  });

  it("names blanks and slicers without a title", () => {
    expect([null, "", "a", 0, false].map((value) => valueLabel(value, undefined, calendar))).toEqual(["(blank)", "(empty text)", "a", "0", "false"]);
    expect(slicerName(slicer("s", {}, ["donors.home_state"]))).toBe("Home state");
    expect(slicerName(slicer("s"), "Region of the donor")).toBe("Region of the donor");
    expect(slicerName(slicer("s", {}, ["donors.region"], { title: "Where" }), "Region")).toBe("Where");
    expect(slicerName(slicer("s", {}, []))).toBe("Slicer");
  });
});

describe("slicers of other pages", () => {
  const pages = [{ id: "one", title: "One" }, { id: "two", title: "Two" }];
  const on = (page: string, id: string, options: Partial<SlicerOptions> = {}) => slicer(id, options, ["donors.region"], { page });
  const found = (spec: Spec, page?: string) => slicersElsewhere(spec, page).map((item) => item.id);

  it("are those that filter something on this page and are not shown on it", () => {
    const spec = dashboard(
      [on("one", "everywhere", { scope: "dashboard" }), on("one", "here"), on("one", "picked", { scope: { pages: ["two"] } }), kpi("k", "two")],
      { pages },
    );
    expect(found(spec, "two")).toEqual(["everywhere", "picked"]);
    expect(found(spec, "one")).toEqual([]);
  });

  it("are left out when this page shows the same selection, or nothing on it reacts", () => {
    const shared = { scope: "dashboard", syncGroup: "g" } as const;
    const spec = dashboard([on("one", "a", shared), on("two", "b", shared), kpi("k", "two")], { pages });
    expect(found(spec, "two")).toEqual([]);
    const off = dashboard([on("one", "a", { scope: "dashboard" }), kpi("k", "two")], { pages, interactions: { matrix: { a: { k: "none" } } } });
    expect(found(off, "two")).toEqual([]);
    const text: Item = { ...kpi("t", "two"), visual: "text" };
    expect(found(dashboard([on("one", "a", { scope: "dashboard" }), text], { pages }), "two")).toEqual([]);
    expect(found(dashboard([slicer("a"), kpi("k")]))).toEqual([]);
  });
});
