// The pages of a dashboard, and the editor's changes that touch more than one part of
// it: nothing may be left that names an item or a page that is gone, and the slicers that
// share a selection must stay able to (backend/opsis/dashboards/checks.py). Each function
// returns a new spec. Tested in pages.test.ts.
import { type Item, type Manifest, type Page, type Position, type Reaction, type Spec, type ViewState, can, newId } from "./dashboard";
import { isSlicer, selectionKey } from "./interactions";

/** The visual of an item: `of` of the catalogue (visuals/catalog.ts). */
type VisualOf = (item: Item) => Pick<Manifest, "capabilities"> | undefined;

/** The page shown: the one chosen, or else the first. None when a dashboard has no pages. */
export const currentPage = (spec: Spec, state: Pick<ViewState, "page">): Page | undefined =>
  spec.pages?.find((page) => page.id === state.page) ?? spec.pages?.[0];

export const itemsOn = (spec: Spec, page: string | undefined): Item[] =>
  spec.pages?.length ? spec.items.filter((item) => item.page === page) : spec.items;

/** Every name in use. A page, a filter, an item and a sync group never share one. */
export const usedIds = (spec: Spec): string[] => [
  ...spec.items.flatMap((item) => [item.id, item.slicer?.syncGroup ?? item.id]),
  ...(spec.filters ?? []).map((control) => control.id),
  ...(spec.pages ?? []).map((page) => page.id),
];

// ---- where a new item goes ----------------------------------------------------------

const bottomOf = (items: Item[]) => Math.max(0, ...items.map(({ position }) => position.y + position.h));

/** Beside the last item added to a page when it fits there, or else below everything. */
export function placeFor(spec: Spec, page: string | undefined, size: { w: number; h: number }): Position {
  const items = itemsOn(spec, page);
  const w = Math.min(size.w, spec.layout.columns);
  const last = items.at(-1)?.position;
  const beside = last && { x: last.x + last.w, y: last.y, w, h: size.h };
  const free = (at: Position) =>
    items.every(({ position: p }) => at.x >= p.x + p.w || p.x >= at.x + at.w || at.y >= p.y + p.h || p.y >= at.y + at.h);
  return beside && beside.x + w <= spec.layout.columns && free(beside) ? beside : { x: 0, y: bottomOf(items), w, h: size.h };
}

// ---- pages ------------------------------------------------------------------------------

/** Another page, at the end. The first time, what is there already becomes page 1. */
export function addPage(spec: Spec): { spec: Spec; id: string } {
  let pages = spec.pages ?? [];
  let items = spec.items;
  const taken = usedIds(spec);
  if (pages.length === 0) {
    const first = { id: newId("p", taken), title: "Page 1" };
    pages = [first];
    items = items.map((item) => ({ ...item, page: first.id }));
  }
  const titles = new Set(pages.map((page) => page.title));
  let number = pages.length + 1;
  while (titles.has(`Page ${number}`)) number++;
  const added = { id: newId("p", [...taken, ...pages.map((page) => page.id)]), title: `Page ${number}` };
  return { spec: { ...spec, pages: [...pages, added], items }, id: added.id };
}

export const renamePage = (spec: Spec, id: string, title: string): Spec => ({
  ...spec,
  pages: spec.pages?.map((page) => (page.id === id ? { ...page, title } : page)),
});

/** One place to the left (-1) or to the right (1). */
export function movePage(spec: Spec, id: string, by: -1 | 1): Spec {
  const pages = [...(spec.pages ?? [])];
  const from = pages.findIndex((page) => page.id === id);
  const to = from + by;
  if (from < 0 || to < 0 || to >= pages.length) return spec;
  [pages[from], pages[to]] = [pages[to]!, pages[from]!];
  return { ...spec, pages };
}

/** Without a page and everything on it. The last page stays. */
export function removePage(spec: Spec, id: string, visualOf: VisualOf): Spec {
  const pages = (spec.pages ?? []).filter((page) => page.id !== id);
  if (pages.length === 0) return spec;
  const without = removeItems(spec, itemsOn(spec, id).map((item) => item.id), visualOf);
  const items = without.items.map((item) => {
    const scope = item.slicer?.scope;
    if (typeof scope !== "object" || !scope.pages.includes(id)) return item;
    const left = scope.pages.filter((page) => page !== id);
    return { ...item, slicer: { ...item.slicer!, scope: left.length > 0 ? { pages: left } : undefined } };
  });
  return { ...without, pages, items };
}

// ---- items ------------------------------------------------------------------------------

/** Without what Edit interactions says about items that are gone, or that can no longer
 * react that way. */
function tidy(spec: Spec, visualOf: VisualOf): Spec {
  const matrix = spec.interactions?.matrix;
  if (!matrix) return spec;
  const items = new Map(spec.items.map((item) => [item.id, item]));
  const able = (item: Item | undefined, what: "crossFilter" | "highlight") => Boolean(item && can(visualOf(item), what));
  const rows = Object.entries(matrix).flatMap(([source, row]): [string, Record<string, Reaction>][] => {
    const from = items.get(source);
    if (!from || !(isSlicer(from) || able(from, "crossFilter"))) return [];
    const kept = Object.entries(row).filter(
      ([target, how]) => target !== source && items.has(target) && (how !== "highlight" || able(items.get(target), "highlight")),
    );
    return kept.length > 0 ? [[source, Object.fromEntries(kept)]] : [];
  });
  return { ...spec, interactions: { ...spec.interactions, matrix: rows.length > 0 ? Object.fromEntries(rows) : undefined } };
}

export function removeItems(spec: Spec, ids: string[], visualOf: VisualOf): Spec {
  const gone = new Set(ids);
  const items = spec.items
    .filter((item) => !gone.has(item.id))
    .map((item, _, left) => {
      // A selection shared with nothing else is a slicer's own again. Links keep it.
      const group = item.slicer?.syncGroup;
      const alone = group === item.id && !left.some((other) => other !== item && other.slicer?.syncGroup === group);
      return alone ? { ...item, slicer: { ...item.slicer!, syncGroup: undefined } } : item;
    });
  const filters = spec.filters?.map((control) =>
    control.targets?.some((id) => gone.has(id)) ? { ...control, targets: control.targets.filter((id) => !gone.has(id)) } : control,
  );
  return tidy({ ...spec, items, filters }, visualOf);
}

/** On another page, an item's place among others on a phone is still to be chosen. */
const placeless = ({ phone }: Item): Pick<Item, "phone"> => (phone ? { phone: { ...phone, order: undefined } } : {});

/** On another page, below what is there. */
export function moveToPage(spec: Spec, id: string, page: string): Spec {
  const y = bottomOf(itemsOn(spec, page));
  const moved = (item: Item): Item => ({ ...item, ...placeless(item), page, position: { ...item.position, x: 0, y } });
  return { ...spec, items: spec.items.map((item) => (item.id === id && item.page !== page ? moved(item) : item)) };
}

/** What a slicer's selection looks like: a list, a dropdown and tiles are one kind. */
function kindOf({ slicer }: Item): string | undefined {
  if (slicer?.type === "date") return `date ${slicer.dateMode ?? "between"}`;
  return slicer && ["list", "dropdown", "tiles"].includes(slicer.type) ? "values" : slicer?.type;
}

/** An item after a change to it. The slicers that share its selection get the same field,
 * values, default and order, and when it is another kind of slicer now, they are too. */
export function updateItem(spec: Spec, next: Item, visualOf: VisualOf): Spec {
  const group = next.slicer?.syncGroup;
  const items = spec.items.map((item) => {
    if (item.id === next.id) return next;
    if (!group || item.slicer?.syncGroup !== group) return item;
    const { type, dateMode, multi, sort, default: start } = next.slicer!;
    const slicer = { ...item.slicer, multi, sort, default: start, ...(kindOf(item) === kindOf(next) ? {} : { type, dateMode }) };
    return { ...item, bindings: next.bindings, filters: next.filters, slicer };
  });
  return tidy({ ...spec, items }, visualOf);
}

// ---- one selection on several pages ----------------------------------------------------

/** The slicers that share a slicer's selection, itself included. */
export const sharing = (spec: Spec, slicer: Item): Item[] =>
  spec.items.filter((item) => isSlicer(item) && selectionKey(item) === selectionKey(slicer));

/** Show a slicer on another page too, with one selection for both. */
export function shareOn(spec: Spec, id: string, page: string): Spec {
  const slicer = spec.items.find((item) => item.id === id);
  if (!slicer?.slicer || sharing(spec, slicer).some((item) => item.page === page)) return spec;
  // Named after the slicer, so links that already have its selection still do.
  const syncGroup = slicer.slicer.syncGroup ?? id;
  const copy: Item = {
    ...slicer,
    ...placeless(slicer),
    id: newId("s", usedIds(spec)),
    page,
    position: { ...slicer.position, y: bottomOf(itemsOn(spec, page)) },
    slicer: { ...slicer.slicer, syncGroup },
  };
  const items = spec.items.map((item) => (item.id === id ? { ...item, slicer: { ...item.slicer!, syncGroup } } : item));
  const matrix = spec.interactions?.matrix;
  const shared = { ...spec, items: [...items, copy] };
  if (!matrix?.[id]) return shared;
  return { ...shared, interactions: { ...spec.interactions, matrix: { ...matrix, [copy.id]: matrix[id] } } };
}

// ---- Edit interactions -----------------------------------------------------------------

/** How an item reacts to a selection in another one. Slicers that share their selection
 * filter together, so what is said of one holds for all of them. */
export function setReaction(spec: Spec, source: string, target: string, how: Reaction): Spec {
  const from = spec.items.find((item) => item.id === source);
  if (!from) return spec;
  const sources = isSlicer(from) ? sharing(spec, from).map((item) => item.id) : [source];
  const matrix = { ...spec.interactions?.matrix };
  for (const id of sources.filter((other) => other !== target)) {
    const row = { ...matrix[id], [target]: how };
    if (how === "filter") delete row[target]; // what a pair does when nothing is said
    if (Object.keys(row).length > 0) matrix[id] = row;
    else delete matrix[id];
  }
  return { ...spec, interactions: { ...spec.interactions, matrix: Object.keys(matrix).length > 0 ? matrix : undefined } };
}
