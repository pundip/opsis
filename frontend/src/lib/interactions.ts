// Which items a slicer, or a value selected in a visual, can filter (ADR-033, ADR-041).
// The server works out what each one does to a query, from the model. The browser only
// follows the rules of pages and of Edit interactions, to leave out of an item's request
// what cannot change it: a click then refreshes no more than it has to.
import type { CrossFilter, Item, Reaction, Spec, ViewState } from "./dashboard";

export const SLICER = "slicer";
export const isSlicer = (item: Item): boolean => item.visual === SLICER;

/** What a slicer's selection is kept under: the slicers of a sync group share one. */
export const selectionKey = (slicer: Item): string => slicer.slicer?.syncGroup || slicer.id;

export function reactionOf(spec: Spec, source: string, target: string): Reaction {
  return spec.interactions?.matrix?.[source]?.[target] ?? "filter";
}

/** Whether the target is on a page the source filters: a slicer's scope, or for a
 * selection in a visual its own page. */
export function withinReach(source: Item, target: Item): boolean {
  if (source.id === target.id) return false;
  const scope = isSlicer(source) ? (source.slicer?.scope ?? "page") : "page";
  if (scope === "dashboard") return true;
  if (typeof scope === "object") return target.page !== undefined && scope.pages.includes(target.page);
  return source.page === target.page;
}

export interface RelevantState extends Omit<ViewState, "cross" | "page"> {
  cross: Omit<CrossFilter, "label">[];
}

/** The part of the view state that can change an item. What is selected in the item
 * itself is left out: it does not filter itself, so it keeps its values. */
export function relevantState(spec: Spec, item: Item, state: ViewState): RelevantState {
  const sources = spec.items.filter((other) => withinReach(other, item) && reactionOf(spec, other.id, item.id) !== "none");
  const keys = new Set(sources.filter(isSlicer).map(selectionKey));
  if (isSlicer(item)) keys.delete(selectionKey(item));
  const known = new Set(spec.items.map((other) => other.id));
  const reaching = new Set(sources.map((other) => other.id));
  const controls = new Map((spec.filters ?? []).map((control) => [control.id, control]));
  const grain = state.grains[item.id];
  return {
    filters: Object.fromEntries(
      Object.entries(state.filters).filter(([id]) => controls.get(id)?.targets?.includes(item.id) ?? true),
    ),
    slicers: Object.fromEntries(Object.entries(state.slicers).filter(([key]) => keys.has(key))),
    // A selection from an item that is no longer there (an old link) still applies.
    cross: isSlicer(item)
      ? []
      : state.cross
          .filter((c) => c.source !== item.id && (reaching.has(c.source) || !known.has(c.source)))
          .map(({ field, values, source }) => ({ field, values, source })),
    grains: grain ? { [item.id]: grain } : {},
  };
}
