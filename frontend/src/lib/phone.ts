// A dashboard on a phone (ADR-043): the slicers of a page are buttons in a bar at the top,
// and its other items are stacked under that, at full width. `phone` on an item says what
// is to be different: whether it is there, its place, and its height. Pure functions,
// tested in phone.test.ts.
import type { Item, PhoneOptions, Spec } from "./dashboard";
import { isSlicer } from "./interactions";
import { itemsOn } from "./pages";

/** A page as a phone shows it, each part in order. */
export interface PhonePage {
  slicers: Item[];
  tiles: Item[];
  /** What it leaves out. */
  hidden: Item[];
}

/** By the places given, and then as the page is read: from the top, and from the left. */
function inOrder(items: Item[]): Item[] {
  const placed = items.filter((item) => item.phone?.order !== undefined);
  const others = items.filter((item) => item.phone?.order === undefined);
  const read = (a: Item, b: Item) => a.position.y - b.position.y || a.position.x - b.position.x;
  return [...placed.sort((a, b) => a.phone!.order! - b.phone!.order! || read(a, b)), ...others.sort(read)];
}

export function onPhone(spec: Spec, page: string | undefined): PhonePage {
  const items = inOrder(itemsOn(spec, page));
  const shown = items.filter((item) => !item.phone?.hidden);
  return {
    slicers: shown.filter(isSlicer),
    tiles: shown.filter((item) => !isSlicer(item)),
    hidden: items.filter((item) => item.phone?.hidden),
  };
}

// ---- heights ------------------------------------------------------------------------------

/** Between two tiles, in pixels, on the grid too. */
export const GAP = 12;
/** What a phone shows at once, more or less: a tile is no higher unless it is made so. */
const TALLEST = 560;
/** These are as high as what is in them. Everything else is drawn to fit a height. */
const FITTED = new Set(["kpi", "text"]);

/** Rows of the grid in pixels, with the gaps between them. */
export const heightOf = (rows: number, rowHeight: number): number => rows * rowHeight + (rows - 1) * GAP;

/** The rows that come closest to a height in pixels. */
export const rowsIn = (height: number, rowHeight: number): number => Math.max(1, Math.round((height + GAP) / (rowHeight + GAP)));

/** How high a tile is, in pixels. Undefined: as high as what is in it. */
export function phoneHeight(item: Item, rowHeight: number): number | undefined {
  if (item.phone?.h) return heightOf(item.phone.h, rowHeight);
  return FITTED.has(item.visual) ? undefined : Math.min(heightOf(item.position.h, rowHeight), TALLEST);
}

// ---- the Phone layout of the editor -------------------------------------------------------

/** An item with these options changed. What is undefined goes, and then an empty `phone`. */
function withPhone(item: Item, options: PhoneOptions): Item {
  const kept = Object.entries({ ...item.phone, ...options }).filter(([, value]) => value !== undefined && value !== false);
  return { ...item, phone: kept.length > 0 ? Object.fromEntries(kept) : undefined };
}

export const setPhone = (spec: Spec, id: string, options: PhoneOptions): Spec => ({
  ...spec,
  items: spec.items.map((item) => (item.id === id ? withPhone(item, options) : item)),
});

/** Move an item to a place among those shown: a slicer among the slicers, and another
 * item among the tiles. Every item of the page then has a place. One that is hidden keeps
 * its own, to come back to. */
export function movePhone(spec: Spec, page: string | undefined, id: string, to: number): Spec {
  const all = inOrder(itemsOn(spec, page));
  const { slicers, tiles } = onPhone(spec, page);
  const group = slicers.some((item) => item.id === id) ? slicers : tiles;
  const from = group.findIndex((item) => item.id === id);
  const target = group[to];
  if (from < 0 || !target || to === from) return spec;
  const others = all.filter((item) => item.id !== id);
  others.splice(others.indexOf(target) + (to > from ? 1 : 0), 0, group[from]!);
  const places = new Map(others.map((item, place) => [item.id, place]));
  return { ...spec, items: spec.items.map((item) => (places.has(item.id) ? withPhone(item, { order: places.get(item.id) }) : item)) };
}

/** Whether anything of a page is not left to Opsis. */
export const isArranged = (spec: Spec, page: string | undefined): boolean =>
  itemsOn(spec, page).some((item) => Object.values(item.phone ?? {}).some((value) => value !== undefined && value !== false));

/** Leave all of a page to Opsis again. */
export function resetPhone(spec: Spec, page: string | undefined): Spec {
  const here = new Set(itemsOn(spec, page));
  return { ...spec, items: spec.items.map((item) => (here.has(item) && item.phone ? { ...item, phone: undefined } : item)) };
}
