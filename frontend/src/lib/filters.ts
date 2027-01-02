// What filters a page, and what of it is chosen: for the bar above a dashboard and for the
// row of buttons that a phone has instead. Pure functions, tested in filters.test.ts.
import type { AppConfig } from "./config";
import type { FilterControl, Spec, ViewState } from "./dashboard";
import { daysLabel, fieldName, relativeLabel, selectedIn, selectionLabel, slicerName, slicersElsewhere, withSelection } from "./slicers";

type Calendar = AppConfig["calendar"];

export const filterName = (control: FilterControl): string => control.label ?? fieldName(control.field);

/** What is chosen in a filter: by a viewer, or else what the dashboard starts with. */
export const chosenIn = (state: ViewState, { id, default: start }: FilterControl): unknown => (id in state.filters ? state.filters[id] : start);

export const choose = (now: ViewState, { id }: FilterControl, value: unknown): ViewState => ({ ...now, filters: { ...now.filters, [id]: value } });

/** What a filter that filters nothing holds. */
export const NO_CHOICE: Record<FilterControl["type"], unknown> = { dateRange: { relative: "all_time" }, multiSelect: [], select: null, search: "" };

export interface DateChoice {
  relative?: string;
  from?: string;
  to?: string;
}

/** What is chosen in a filter, in a few words. Null when it filters nothing. */
export function filterLabel(control: FilterControl, value: unknown, calendar: Calendar): string | null {
  if (value === null || value === undefined || value === "") return null;
  if (control.type === "dateRange") {
    const { relative, from, to } = value as DateChoice;
    if (relative) return relative === "all_time" ? null : relativeLabel(relative);
    return daysLabel(from || undefined, to || undefined, calendar);
  }
  if (!Array.isArray(value)) return String(value);
  return value.length === 0 ? null : value.length <= 2 ? value.join(", ") : `${value.length} selected`;
}

/** What cannot be changed, as in parts of an exported file: a filter or a visual by its id,
 * and a slicer by what its selection is kept under. */
type Fixed = (id: string) => boolean;
const nothing: Fixed = () => false;

/** Whether a viewer has chosen anything, which Reset filters undoes. */
export const isChosen = (state: ViewState, fixed: Fixed = nothing): boolean =>
  [...Object.keys(state.filters), ...Object.keys(state.slicers), ...state.cross.map(({ source }) => source)].some((id) => !fixed(id));

export function withoutChoices(now: ViewState, fixed: Fixed = nothing): ViewState {
  const left = (chosen: Record<string, unknown>) => Object.fromEntries(Object.entries(chosen).filter(([id]) => fixed(id)));
  return { ...now, filters: left(now.filters), slicers: left(now.slicers), cross: now.cross.filter(({ source }) => fixed(source)) };
}

/** A selection that filters the page and is made where it may not be seen. */
export interface Unseen {
  key: string;
  label: string;
  /** The state without it. Absent where it may not be removed. */
  without?: (now: ViewState) => ViewState;
}

/** In slicers that the page does not show, and then in its visuals. */
export function unseenSelections(
  spec: Spec,
  page: string | undefined,
  state: ViewState,
  calendar: Calendar,
  { phone = false, fixed = nothing }: { phone?: boolean; fixed?: Fixed } = {},
): Unseen[] {
  const pageOf = new Map(spec.items.map((item) => [item.id, item.page]));
  const elsewhere = slicersElsewhere(spec, page, phone).flatMap((slicer): Unseen[] => {
    const label = selectionLabel(slicer, selectedIn(spec, state, slicer), calendar);
    if (label === null) return [];
    const stays = slicer.slicer?.showClear === false || fixed(slicer.id);
    const without = stays ? undefined : (now: ViewState) => withSelection(spec, now, slicer, null);
    return [{ key: slicer.id, label: `${slicerName(slicer)}: ${label}`, without }];
  });
  // One from an item that is gone (an old link) still filters, so it is shown.
  const cross = state.cross
    .filter(({ source }) => !pageOf.has(source) || pageOf.get(source) === page)
    .map(({ source, field, label }) => ({
      key: source,
      label: `${fieldName(field)}: ${label}`,
      without: fixed(source) ? undefined : (now: ViewState) => ({ ...now, cross: now.cross.filter((c) => c.source !== source) }),
    }));
  return [...elsewhere, ...cross];
}
