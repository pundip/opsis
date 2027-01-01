// Setting up a slicer in the editor: the fields that suit each type, and what a change
// of type or field does to the rest of its options. Each function returns a new item
// that the server accepts (backend/opsis/dashboards/checks.py). Tested in
// slicerSetup.test.ts.
import { type Binding, type DateMode, type Item, type SlicerOptions, type SlicerType, bindingField } from "./dashboard";
import type { Field, Grain } from "./semantic";
import { asDefault } from "./slicers";

export interface SlicerKind {
  type: SlicerType;
  name: string;
  description: string;
  size: { w: number; h: number };
}

export const SLICER_KINDS: SlicerKind[] = [
  { type: "list", name: "List", description: "Checkboxes, one under another.", size: { w: 3, h: 6 } },
  { type: "dropdown", name: "Dropdown", description: "The same list, folded away until it is opened.", size: { w: 3, h: 2 } },
  { type: "tiles", name: "Tiles", description: "A button for each value. Best for a few values.", size: { w: 6, h: 2 } },
  { type: "between", name: "Between", description: "A range of numbers, with a slider.", size: { w: 3, h: 3 } },
  { type: "date", name: "Date", description: "A range of days, the last few months, this financial year, and so on.", size: { w: 4, h: 3 } },
  { type: "hierarchy", name: "Hierarchy", description: "Levels that open, such as financial year, quarter and month.", size: { w: 3, h: 7 } },
];
export const kindFor = (type: SlicerType): SlicerKind => SLICER_KINDS.find((kind) => kind.type === type)!;

export const DATE_MODES: [DateMode, string][] = [
  ["between", "Between two days"],
  ["relative", "The last N days, this financial year, and so on"],
  ["before", "Up to a day"],
  ["after", "From a day on"],
];

/** The options each type has. The others would mean nothing, so they are not kept. */
const VALUES = ["multi", "sort"] as const;
const OPTIONS: Record<SlicerType, readonly (keyof SlicerOptions)[]> = {
  list: [...VALUES, "selectAll", "search"],
  dropdown: [...VALUES, "selectAll", "search"],
  tiles: [...VALUES, "orientation"],
  between: [],
  date: ["dateMode"],
  hierarchy: [...VALUES, "selectAll", "search"],
};
export const has = (type: SlicerType, option: keyof SlicerOptions): boolean => OPTIONS[type].includes(option);

/** Whether a slicer of this type can select the values of a field. */
export const suits = (type: SlicerType, field: Field): boolean =>
  field.kind === "dimension" && (type === "between" ? field.type === "number" : type === "date" ? field.type === "time" : true);

const LADDERS: Grain[][] = [["fiscal_year", "fiscal_quarter", "fiscal_month"], ["year", "quarter", "month"]];
/** The periods of a date, longest first: financial ones where the field has them. */
function periods(field: Field): Grain[] {
  const grains = field.grains ?? [];
  return LADDERS.map((ladder) => ladder.filter((grain) => grains.includes(grain))).find((ladder) => ladder.length > 0) ?? grains.slice(0, 1);
}

const entry = (ref: string, grain: Grain | undefined): Binding => (grain ? { field: ref, grain } : ref);

/** What choosing a field binds: a date gives one choice for each period, except in a
 * slicer of days, and in a hierarchy a level for each. */
export function bind(type: SlicerType, field: Field): Binding[] {
  if (field.type !== "time" || type === "date") return [field.ref];
  const grains = periods(field);
  if (grains.length === 0) return [field.ref];
  return (type === "hierarchy" ? grains : grains.slice(0, 1)).map((grain) => entry(field.ref, grain));
}

const entriesOf = (item: Item): Binding[] => item.bindings?.field ?? [];
const tableOf = (binding: Binding | undefined) => binding && bindingField(binding).split(".")[0];

/** A slicer with other levels (or its one field). What was selected from the old ones
 * goes, and its own filters go with their table. */
export function withLevels(item: Item, levels: Binding[]): Item {
  const same = JSON.stringify(levels) === JSON.stringify(entriesOf(item));
  return {
    ...item,
    bindings: { field: levels },
    filters: tableOf(levels[0]) === tableOf(entriesOf(item)[0]) ? item.filters : undefined,
    slicer: { ...item.slicer!, default: same ? item.slicer?.default : undefined },
  };
}

/** A slicer after its first or only field is chosen. The first date chosen for a new
 * slicer makes it a date slicer, which is what a date is mostly wanted for. */
export function withField(item: Item, field: Field, columns: number): Item {
  const fresh = entriesOf(item).length === 0 && item.slicer?.type === "list" && field.type === "time";
  const typed = fresh ? withType(item, "date", [field], columns) : item;
  return withLevels(typed, bind(typed.slicer!.type, field));
}

/** A slicer of another type. Its field stays when it suits, its size follows when nobody
 * has set it, and its default stays while it means the same. */
export function withType(item: Item, type: SlicerType, fields: Field[], columns: number): Item {
  const before = item.slicer!;
  if (type === before.type) return item;
  const options: Partial<SlicerOptions> = {};
  for (const key of ["showClear", "scope", "syncGroup", ...OPTIONS[type]] as const) {
    if (before[key] !== undefined) Object.assign(options, { [key]: before[key] });
  }
  const [first] = entriesOf(item);
  const field = first && fields.find((f) => f.ref === bindingField(first));
  const alike = has(before.type, "multi") && has(type, "multi");
  let levels: Binding[] = first && alike ? [first] : [];
  // A date has other levels in a hierarchy, and none in a slicer of days.
  if (field && (!alike || (type === "hierarchy" && field.type === "time"))) levels = suits(type, field) ? bind(type, field) : [];
  const { w, h } = item.position;
  const [old, next] = [kindFor(before.type).size, kindFor(type).size];
  const size = w === old.w && h === old.h ? { w: Math.min(next.w, columns - item.position.x), h: next.h } : {};
  const changed = withLevels({ ...item, position: { ...item.position, ...size } }, levels);
  return withOptions({ ...changed, slicer: { ...options, type } }, { default: changed.slicer?.default });
}

/** A slicer with other options. A default that no longer fits them goes. */
export function withOptions(item: Item, options: Partial<SlicerOptions>): Item {
  const next: Item = { ...item, slicer: { ...item.slicer!, ...options } };
  return { ...next, slicer: { ...next.slicer!, default: asDefault(next, next.slicer?.default) } };
}
