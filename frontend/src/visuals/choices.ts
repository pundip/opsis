// What a click on a chart selects: the value of its category, to filter the rest of the
// dashboard by.
import { type ChartResult, displayValue } from "../lib/chartOptions";
import type { Choice } from "../lib/fingers";
import type { RenderProps } from "./types";

/** What a tooltip says on a touch screen: the first tap only shows it. */
export const TAP_AGAIN = "Tap again to filter by it";

export function choicesOf(
  { categoryField, categories, selectable }: ChartResult,
  { data, calendar, onSelect, selected }: RenderProps,
): ((index: number) => Choice | undefined) | undefined {
  if (!onSelect || !selectable || !categoryField) return undefined;
  const column = data.columns.find((c) => c.name === categoryField);
  return (index) => {
    const value = categories?.[index];
    if (value === undefined || value === null) return undefined;
    const on = selected?.field === categoryField && (selected.values as unknown[]).includes(value);
    return {
      key: JSON.stringify(value),
      hint: on ? "Tap again to stop filtering by it" : TAP_AGAIN,
      choose: () => onSelect(categoryField, value, displayValue(value, column, calendar)),
    };
  };
}
