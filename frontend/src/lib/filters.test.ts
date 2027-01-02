import { describe, expect, it } from "vitest";
import { EMPTY_STATE, type FilterControl, type Item, type Spec, type ViewState } from "./dashboard";
import { NO_CHOICE, choose, chosenIn, filterLabel, filterName, isChosen, unseenSelections, withoutChoices } from "./filters";

const calendar = { timezone: "Australia/Melbourne", fiscalYearStartMonth: 1, fiscalYearName: "year" } as unknown as Parameters<typeof filterLabel>[2];
const filter = (type: FilterControl["type"], extra: Partial<FilterControl> = {}): FilterControl => ({ id: "f", type, field: "gifts.gift_date", ...extra });
const label = (type: FilterControl["type"], value: unknown) => filterLabel(filter(type), value, calendar);

describe("the filters of the bar", () => {
  it("are named by their label, or their field", () => {
    expect([filterName(filter("search")), filterName(filter("search", { label: "When" }))]).toEqual(["Gift date", "When"]);
  });

  it("have what a viewer chose, or what the dashboard starts with", () => {
    const control = filter("multiSelect", { default: ["VIC"] });
    expect(chosenIn(EMPTY_STATE, control)).toEqual(["VIC"]);
    expect(chosenIn(choose(EMPTY_STATE, control, []), control)).toEqual([]);
    expect(chosenIn(choose(EMPTY_STATE, filter("select"), null), control)).toBeNull();
  });

  it("say what is chosen in a few words, and nothing when nothing is", () => {
    for (const type of ["select", "multiSelect", "dateRange", "search"] as const) {
      expect([label(type, NO_CHOICE[type]), label(type, undefined)]).toEqual([null, null]);
    }
    expect([label("select", "VIC"), label("select", false), label("select", 0)]).toEqual(["VIC", "false", "0"]);
    expect([label("multiSelect", ["VIC"]), label("multiSelect", ["VIC", "NSW"]), label("multiSelect", ["VIC", "NSW", "WA"])]).toEqual(["VIC", "VIC, NSW", "3 selected"]);
    expect([label("dateRange", { relative: "last_12_months" }), label("dateRange", { relative: "last_7_days" })]).toEqual(["Last 12 months", "Last 7 days"]);
    expect(label("dateRange", { from: "2026-07-01", to: "2026-07-31" })).toBe("1 Jul 2026 to 31 Jul 2026");
    expect([label("dateRange", { from: "2026-07-01", to: "" }), label("dateRange", { from: "", to: "" })]).toEqual(["From 1 Jul 2026", null]);
  });
});

describe("selections made out of sight", () => {
  const visual = (id: string, extra: Partial<Item> = {}): Item => ({ id, visual: "bar", position: { x: 0, y: 0, w: 6, h: 4 }, ...extra });
  const slicer = (id: string, extra: Partial<Item> = {}): Item => ({ ...visual(id, extra), visual: "slicer", bindings: { field: ["donors.region"] }, slicer: { type: "list", ...extra.slicer } });
  const spec: Spec = {
    specVersion: 2, title: "T", layout: { columns: 12, rowHeight: 40 }, interactions: { crossFilter: true },
    items: [visual("a"), visual("b"), slicer("s", { title: "Region", phone: { hidden: true } }), slicer("t", { phone: { hidden: true }, slicer: { type: "list", showClear: false } })],
  };
  const state: ViewState = {
    ...EMPTY_STATE,
    slicers: { s: ["VIC"], t: ["NSW"] },
    cross: [{ field: "gifts.fund", values: ["General"], source: "a", label: "General" }, { field: "gifts.channel", values: ["Web"], source: "gone", label: "Web" }],
  };
  const shown = (phone: boolean) => unseenSelections(spec, undefined, state, calendar, { phone });

  it("are those in visuals, and on a phone those in slicers it leaves out", () => {
    expect(shown(false).map((entry) => entry.label)).toEqual(["Fund: General", "Channel: Web"]);
    expect(shown(true).map((entry) => entry.label)).toEqual(["Region: VIC", "Region: NSW", "Fund: General", "Channel: Web"]);
  });

  it("can be removed one by one, where the slicer allows it, or all at once", () => {
    const [region, fixed, fund] = shown(true);
    expect(region!.without!(state).slicers).toEqual({ t: ["NSW"] });
    expect(fixed!.without).toBeUndefined();
    expect(fund!.without!(state).cross.map((c) => c.source)).toEqual(["gone"]);
    expect([isChosen(state), isChosen(EMPTY_STATE), isChosen(withoutChoices({ ...state, page: "two" }))]).toEqual([true, false, false]);
    expect(withoutChoices({ ...state, page: "two", grains: { a: "year" } })).toEqual({ ...EMPTY_STATE, page: "two", grains: { a: "year" } });
  });

  it("stay where an exported file keeps them", () => {
    const fixed = (id: string) => ["s", "a", "f"].includes(id);
    const removable = unseenSelections(spec, undefined, state, calendar, { phone: true, fixed }).map((entry) => entry.without !== undefined);
    expect(removable).toEqual([false, false, false, true]);
    const left = withoutChoices({ ...state, filters: { f: "x", g: "y" } }, fixed);
    expect([left.filters, left.slicers, left.cross.map((c) => c.source)]).toEqual([{ f: "x" }, { s: ["VIC"] }, ["a"]]);
    expect([isChosen(left, fixed), isChosen(left)]).toEqual([false, true]);
  });
});
